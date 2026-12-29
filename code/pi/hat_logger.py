#!/usr/bin/env python3
"""
hat_logger.py — Hatmosphere air-quality hat, continuous sensor logger.

Reads every sensor every 10 s, writes one CSV row per cycle, takes a JPEG
every 60 s, and drives the OLED as a system-health panel (not a readings
display — the goal is to confirm data is flowing while walking).

Hardware: Pi Zero 2 W, Raspberry Pi OS Trixie, ~/hat-env venv.
Usage:
    source ~/hat-env/bin/activate
    python3 /home/tgood112/hat_logger.py
"""

import csv
import logging
import math
import os
import signal
import struct
import subprocess
import sys
import time
import wave
from datetime import datetime
from pathlib import Path

import board
import busio
import numpy as np
import pynmea2
import serial

import adafruit_ssd1306
import adafruit_ltr390
import adafruit_scd4x
from adafruit_ads1x15.ads1115 import ADS1115
from adafruit_ads1x15.analog_in import AnalogIn
from adafruit_bme280 import basic as _bme_mod
from PIL import Image, ImageDraw, ImageFont
from picamera2 import Picamera2


# ── Timing ────────────────────────────────────────────────────────────────────
SENSOR_INTERVAL = 10   # seconds between CSV rows
PHOTO_INTERVAL  = 60   # seconds between photos (must be a multiple of SENSOR_INTERVAL)

# ── Warm-up thresholds ────────────────────────────────────────────────────────
SCD41_WARMUP_S      = 300   # 5 min until CO2 readings are trustworthy
MICS_BASELINE_END_S = 30    # capture clean-air baseline for the first 30 s

# ── I²C addresses (confirmed via i2cdetect -y 1) ──────────────────────────────
I2C_SCD41  = 0x62
I2C_BME280 = 0x76   # GY-BME280 purple board default; falls back to 0x77
I2C_LTR390 = 0x53
I2C_ADS    = 0x48   # ADS1115 with ADDR→GND
I2C_OLED   = 0x3C   # SSD1306 128×64; verify with i2cdetect

# ── Serial ports ──────────────────────────────────────────────────────────────
# GPS: hardware UART freed by disabling BT (disable-bt + enable_uart=1 in config.txt)
#      /dev/ttyAMA0 and /dev/ttyS0 do NOT exist on this build — always use serial0
GPS_PORT = '/dev/serial0'
GPS_BAUD = 9600

# PMS5003: CP2102 USB-serial adapter, read-only (TX→RXD only, never reverse)
PMS_PORT = '/dev/ttyUSB0'
PMS_BAUD = 9600

# ── Microphone: ICS-43434 via I²S, ALSA card 1 ───────────────────────────────
# Confirmed at bring-up: card 1 = sndrpigooglevoi (googlevoicehat-soundcard overlay)
MIC_DEVICE   = 'plughw:1'
MIC_FORMAT   = 'S32_LE'    # 32-bit signed little-endian (ICS-43434 native width)
MIC_RATE     = 48000
MIC_CHANNELS = 2
MIC_DURATION = 1            # seconds to capture per cycle
MIC_TMPFILE  = '/tmp/hat_mic.wav'

# ── ADS1115 channel mapping (MICS-6814) ──────────────────────────────────────
# A0=NO₂, A1=CO, A2=NH₃ — verify against your silkscreen wiring before trusting
MICS_GAIN = 1               # ±4.096 V range; MICS powered at 3.3 V (relative data)

# ── Output paths (absolute — required for headless/boot operation) ────────────
DATA_DIR     = Path('/home/tgood112/hat_data')
PHOTO_DIR    = DATA_DIR / 'photos'
BASELINE_CSV = DATA_DIR / 'mics_baseline.csv'

# ── CSV column order — must match spec §7.9 exactly ───────────────────────────
CSV_COLUMNS = [
    'timestamp',
    'scd41_co2_ppm', 'scd41_temp_c', 'scd41_rh_pct',
    'bme280_temp_c', 'bme280_rh_pct', 'bme280_pressure_hpa',
    'ltr390_uv_raw', 'ltr390_uvi', 'ltr390_light_lux',
    'mics_no2_volt', 'mics_no2_raw', 'mics_co_volt', 'mics_co_raw',
    'mics_nh3_volt', 'mics_nh3_raw',
    'pms_pm1_0', 'pms_pm2_5', 'pms_pm10',
    'gps_fix', 'gps_lat', 'gps_lon', 'gps_alt_m', 'gps_sats',
    'mic_rms', 'mic_dbfs',
    'photo_file', 'warmed_up',
    'health_scd41', 'health_bme280', 'health_ltr390', 'health_ads1115',
    'health_pms5003', 'health_gps', 'health_mic',
]

# ── LTR390 mode constants (module-level in adafruit_ltr390; fall back to raw ints) ──
_LTR_ALS = getattr(adafruit_ltr390, 'ALS', getattr(adafruit_ltr390, 'MODE_ALS', 0))
_LTR_UVS = getattr(adafruit_ltr390, 'UVS', getattr(adafruit_ltr390, 'MODE_UVS', 1))

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s %(levelname)s %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S',   # full date so service.log is readable across days
)
log = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Utility
# ─────────────────────────────────────────────────────────────────────────────

def _try(label, fn):
    """Call fn(); log success or failure. Returns result or None."""
    try:
        v = fn()
        log.info('%s: OK', label)
        return v
    except Exception as exc:
        log.error('%s: FAILED — %s', label, exc)
        return None


# ─────────────────────────────────────────────────────────────────────────────
# Hardware initialisation
# ─────────────────────────────────────────────────────────────────────────────

def _init_scd41(i2c):
    s = adafruit_scd4x.SCD4X(i2c)
    # Stop any in-progress measurement (handles script restart cleanly)
    s.stop_periodic_measurement()
    s.start_periodic_measurement()   # produces one reading every ~5 s
    return s


def _init_bme280(i2c):
    # GY-BME280 purple boards default to 0x76 but can be 0x77; try both
    for addr in (I2C_BME280, 0x77):
        try:
            return _bme_mod.Adafruit_BME280_I2C(i2c, address=addr)
        except Exception:
            pass
    raise RuntimeError('BME280 not found at 0x76 or 0x77')


def _init_ltr390(i2c):
    return adafruit_ltr390.LTR390(i2c)


def _init_ads(i2c):
    ads = ADS1115(i2c, address=I2C_ADS)
    ads.gain = MICS_GAIN   # set after construction; P0-P3 live on the class, not the module
    # MICS-6814: NO₂→A0, CO→A1, NH₃→A2 (A3 unused)
    return AnalogIn(ads, 0), AnalogIn(ads, 1), AnalogIn(ads, 2)  # A0=NO₂, A1=CO, A2=NH₃


def _init_oled(i2c):
    oled = adafruit_ssd1306.SSD1306_I2C(128, 64, i2c, addr=I2C_OLED)
    oled.fill(0)
    oled.show()
    return oled


def _init_pms():
    # exclusive=True: if another process (e.g. a leftover `cat`) holds the port,
    # this raises immediately rather than silently sharing and corrupting reads.
    ser = serial.Serial(PMS_PORT, PMS_BAUD, timeout=2.0, exclusive=True)
    ser.reset_input_buffer()
    return ser


def _init_camera():
    cam = Picamera2()
    # OV5647 (Zero Spy Camera) — modest resolution to keep file sizes manageable
    cam.configure(cam.create_still_configuration(main={'size': (1296, 972)}))
    cam.start()
    time.sleep(2.0)   # let auto-exposure settle before first capture
    return cam


# ─────────────────────────────────────────────────────────────────────────────
# Sensor reads
# ─────────────────────────────────────────────────────────────────────────────

def read_scd41(scd):
    """
    Poll data_ready (up to 2 s) then read all three values.
    Reading .CO2 triggers the hardware fetch; .temperature/.relative_humidity
    return the same packet's cached values.
    """
    deadline = time.monotonic() + 2.0
    while not scd.data_ready:
        if time.monotonic() > deadline:
            raise TimeoutError('SCD41 data_ready timeout')
        time.sleep(0.05)
    return scd.CO2, scd.temperature, scd.relative_humidity


def read_bme280(bme):
    return bme.temperature, bme.humidity, bme.pressure


def read_ltr390(ltr):
    """
    LTR390 can only be in one mode at a time.
    Switch to UV mode, wait one measurement cycle, read UV data,
    then switch to ALS mode and read lux.
    """
    ltr.mode = _LTR_UVS
    time.sleep(0.12)
    uv_raw = ltr.uvs
    uvi    = ltr.uvi

    ltr.mode = _LTR_ALS
    time.sleep(0.12)
    lux = ltr.lux

    return uv_raw, uvi, lux


_ADS_PGA_V   = 4.096    # full-scale voltage for gain=1 (±4.096 V)
_ADS_MAX_CNT = 32767   # max positive count for a 16-bit signed ADC

def _counts_to_volts(raw):
    return raw * _ADS_PGA_V / _ADS_MAX_CNT

def read_ads(no2_ch, co_ch, nh3_ch):
    """
    Read one sample per channel (one I2C transaction each) then compute
    voltage locally. Reading .voltage and .value separately triggers two
    hardware reads per channel — the library re-issues a full conversion
    each time — which doubles I2C traffic and can cause intermittent
    failures if any of the six transactions gets an error.
    """
    n_r = no2_ch.value   # single read, A0 = NO₂
    c_r = co_ch.value    # single read, A1 = CO
    h_r = nh3_ch.value   # single read, A2 = NH₃
    return (
        _counts_to_volts(n_r), n_r,
        _counts_to_volts(c_r), c_r,
        _counts_to_volts(h_r), h_r,
    )


def read_pms(ser):
    """
    Read one PMS5003 32-byte frame. Returns (pm1_0_atm, pm2_5_atm, pm10_atm) µg/m³.

    Frame layout (Plantower datasheet):
      [0-1]   0x42 0x4D start bytes
      [2-3]   frame length = 28
      [4-9]   PM1.0/PM2.5/PM10 CF=1 (standard)
      [10-15] PM1.0/PM2.5/PM10 atmospheric  ← logged values
      [16-27] particle counts by diameter bin
      [28-29] reserved
      [30-31] checksum = sum(bytes[0:30]) big-endian uint16

    Why the flush: sensor streams at ~1 Hz, but we read every 10 s, so up to
    10 stale frames queue in the kernel buffer. Without flushing, we can begin
    parsing mid-frame and get a checksum error on every cycle. After
    reset_input_buffer() the next byte we see is the start of a fresh frame;
    at 9600 baud that arrives within ~1 s, well inside the 3 s deadline.
    """
    # Discard stale queued frames before syncing to a fresh one
    ser.reset_input_buffer()

    deadline = time.monotonic() + 3.0   # ≤1 s wait for next frame + 30-byte read margin
    while time.monotonic() < deadline:
        b = ser.read(1)
        if not b:
            # read(1) hit the port timeout — no bytes arriving at all
            continue
        if b != b'\x42':
            continue
        b2 = ser.read(1)
        if b2 != b'\x4D':
            continue
        rest = ser.read(30)
        if len(rest) != 30:
            log.debug('PMS5003: short read (%d/30 bytes)', len(rest))
            continue
        frame     = b'\x42\x4D' + rest
        cs_calc   = sum(frame[:30])
        cs_stored = struct.unpack('>H', frame[30:32])[0]
        if cs_calc != cs_stored:
            log.debug('PMS checksum mismatch (calc=%d stored=%d)', cs_calc, cs_stored)
            continue
        pm1, pm25, pm10 = struct.unpack('>HHH', frame[10:16])
        return pm1, pm25, pm10
    raise TimeoutError('PMS5003: no valid frame in 3.0 s')


def read_gps(ser):
    """
    Read NMEA sentences for a fixed 2.0-second window.

    The NEO-6M emits one burst of sentences per second (GGA, GSA, GSV, RMC)
    lasting ~100-200 ms, then goes silent for ~800 ms.  The previous 0.5 s
    window with `break` on empty frequently landed in the silent gap and
    returned fix=0 even when the hardware had a valid lock.

    Key fix: 2.0 s window guarantees at least one full burst regardless of
    where in the 1-second cycle the read starts.  An empty readline() means
    mid-burst silence, NOT end of data — do NOT break, just loop back.
    readline() already blocks for up to ser.timeout (0.2 s) before returning
    b'', so the loop doesn't busy-spin during silence.

    sats is populated from GGA (used-in-fix count) when available, and from
    GSV (total-in-view) when not — so it climbs during acquisition even
    before a fix is established, giving a visible progress indicator on the OLED.

    Returns (fix_qual, lat, lon, alt_m, sats).  Blanks when no fix.
    """
    fix, lat, lon, alt, sats = 0, '', '', '', ''
    deadline = time.monotonic() + 2.0

    while time.monotonic() < deadline:
        try:
            raw = ser.readline()   # blocks up to ser.timeout (0.2 s) if silent
        except Exception:
            continue               # port hiccup; keep trying until deadline

        if not raw:
            # Silent gap between 1 Hz bursts — keep looping, next burst is coming.
            # This is the critical change: the old `break` here was the bug.
            continue

        try:
            line = raw.decode('ascii', errors='replace').strip()
            if not line.startswith('$'):
                continue
            msg = pynmea2.parse(line)
        except Exception:
            continue

        stype = msg.sentence_type

        # GGA: primary source — fix quality, position, altitude, sats used in fix.
        # Read num_sats even when fix=0; it climbs during acquisition.
        if stype == 'GGA':
            try:
                if msg.num_sats:
                    sats = msg.num_sats
                if msg.gps_qual and int(msg.gps_qual) > 0:
                    fix = int(msg.gps_qual)
                    lat = msg.latitude
                    lon = msg.longitude
                    alt = msg.altitude
            except Exception:
                pass

        # RMC: fallback lat/lon source when GGA hasn't yielded a fix yet
        elif stype == 'RMC':
            try:
                if msg.status == 'A' and not lat:
                    fix = 1
                    lat = msg.latitude
                    lon = msg.longitude
            except Exception:
                pass

        # GSV: total satellites in view — available before fix, useful for
        # watching acquisition progress on the OLED satellite count display.
        # Only used if GGA hasn't already populated sats.
        elif stype == 'GSV':
            try:
                n = msg.num_sv_in_view
                if n and not sats:
                    sats = str(n)
            except Exception:
                pass

    return fix, lat, lon, alt, sats


def capture_mic():
    """
    Spawn arecord for MIC_DURATION seconds, load the WAV, and compute RMS
    and dBFS. Returns (rms, dbfs).

    S32_LE is 32-bit signed; full scale = 2^31. Low bits are thermal noise —
    compute RMS on raw int32 values, don't shift them.
    """
    subprocess.run(
        ['arecord',
         '-D', MIC_DEVICE,
         '-f', MIC_FORMAT,
         '-r', str(MIC_RATE),
         '-c', str(MIC_CHANNELS),
         '-d', str(MIC_DURATION),
         '-q',              # suppress arecord's own progress output
         MIC_TMPFILE],
        check=True,
        capture_output=True,
        timeout=MIC_DURATION + 5,
    )
    with wave.open(MIC_TMPFILE, 'rb') as wf:
        raw = wf.readframes(wf.getnframes())
    samples = np.frombuffer(raw, dtype=np.int32).astype(np.float64)
    rms  = float(np.sqrt(np.mean(samples ** 2)))
    dbfs = 20.0 * math.log10(rms / 2_147_483_648.0) if rms > 0.0 else -120.0
    return rms, dbfs


# ─────────────────────────────────────────────────────────────────────────────
# OLED — system health panel
# ─────────────────────────────────────────────────────────────────────────────

_FONT = ImageFont.load_default()   # 6×8 px bitmap → ~21 chars wide on 128 px


def draw_oled(oled, *, now_str, row_n, health, gps_fix, gps_sats,
              pic_n, secs_since_pic, warmed_up):
    """
    System health panel on 128×64 SSD1306.
    Answers at a glance: Is it recording? GPS locked? Anything broken?
    Never raises — an OLED failure must not kill logging.

    Layout (6 rows, ~21 chars each at 6 px/char):
      17:25:30  LOG #142        clock + running row count
      GPS: LOCKED  8 sats       position fix + satellite count
      CO2 OK   ATM OK           SCD41 | BME280  (CO2 shows WARM for first 5 min)
      UV  OK   GAS OK           LTR390 | ADS1115/MICS-6814
      PM  OK   MIC OK           PMS5003 (particulates) | ICS-43434 (microphone)
      PHOTO:  14s ago  #3       seconds since last JPEG + total photo count

    Status tokens are 4 chars so the two columns stay aligned:
      OK   — sensor read succeeded this cycle
      FAIL — sensor read threw an exception this cycle
      WARM — sensor is still in its warm-up period (CO2 only, first 5 min)
    """
    try:
        img  = Image.new('1', (128, 64), 0)
        draw = ImageDraw.Draw(img)

        def _st(ok, warmup=False):
            if warmup:  return 'WARM'
            return 'OK  ' if ok else 'FAIL'

        # Row 0 — clock + row count (advancing clock = loop is alive)
        draw.text((0,  0), f'{now_str}  LOG #{row_n}', font=_FONT, fill=1)

        # Row 1 — GPS fix in plain English
        gps_label = 'LOCKED' if gps_fix else 'NO FIX'
        sat_n     = str(gps_sats).strip() if gps_sats else '0'
        draw.text((0, 10), f'GPS: {gps_label}  {sat_n} sats', font=_FONT, fill=1)

        # Rows 2-4 — sensor health in two aligned columns (4-char status tokens)
        # Column 1 starts at x=0, column 2 starts at char position 9 (54 px)
        co2_s = _st(health['scd41'], warmup=not warmed_up)
        atm_s = _st(health['bme280'])
        draw.text((0, 20), f'CO2 {co2_s} ATM {atm_s}', font=_FONT, fill=1)

        uv_s  = _st(health['ltr390'])
        gas_s = _st(health['ads1115'])
        draw.text((0, 30), f'UV  {uv_s} GAS {gas_s}', font=_FONT, fill=1)

        pm_s  = _st(health['pms5003'])
        mic_s = _st(health['mic'])
        draw.text((0, 40), f'PM  {pm_s} MIC {mic_s}', font=_FONT, fill=1)

        # Row 5 — photo cadence (confirms camera is firing every 60 s)
        secs = min(secs_since_pic, 999)
        draw.text((0, 52), f'PHOTO:{secs:>4}s ago  #{pic_n}', font=_FONT, fill=1)

        oled.image(img.convert('1'))
        oled.show()
    except Exception:
        return False
    return True


# ─────────────────────────────────────────────────────────────────────────────
# File setup
# ─────────────────────────────────────────────────────────────────────────────

def setup_dirs():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PHOTO_DIR.mkdir(parents=True, exist_ok=True)


def open_run_csv():
    ts   = datetime.now().strftime('%Y%m%d_%H%M%S')
    path = DATA_DIR / f'hatlog_{ts}.csv'
    fh   = open(path, 'a', newline='')
    w    = csv.DictWriter(fh, fieldnames=CSV_COLUMNS, extrasaction='ignore')
    if path.stat().st_size == 0:
        w.writeheader()
        fh.flush()
    log.info('CSV: %s', path)
    return fh, w


def open_baseline():
    fh = open(BASELINE_CSV, 'w', newline='')
    w  = csv.writer(fh)
    w.writerow(['timestamp', 'elapsed_s',
                'no2_volt', 'no2_raw', 'co_volt', 'co_raw', 'nh3_volt', 'nh3_raw'])
    fh.flush()
    return fh, w


# ─────────────────────────────────────────────────────────────────────────────
# Main loop
# ─────────────────────────────────────────────────────────────────────────────

def main():
    setup_dirs()

    # ── Hardware init ─────────────────────────────────────────────────────────
    i2c  = busio.I2C(board.SCL, board.SDA)
    scd  = _try('SCD41',   lambda: _init_scd41(i2c))
    bme  = _try('BME280',  lambda: _init_bme280(i2c))
    ltr  = _try('LTR390',  lambda: _init_ltr390(i2c))
    oled = _try('OLED',    lambda: _init_oled(i2c))

    ads_r = _try('ADS1115', lambda: _init_ads(i2c))
    no2_ch, co_ch, nh3_ch = ads_r if ads_r else (None, None, None)

    # Serial sensors: timeout short enough to not stall a 10 s cycle
    gps_ser = _try('GPS',     lambda: serial.Serial(GPS_PORT, GPS_BAUD, timeout=0.2))
    pms_ser = _try('PMS5003', _init_pms)

    camera = _try('Camera', _init_camera)

    # ── Files ─────────────────────────────────────────────────────────────────
    csv_fh, csv_w = open_run_csv()
    bl_fh,  bl_w  = open_baseline()
    baseline_closed = False

    # ── State ─────────────────────────────────────────────────────────────────
    start    = time.monotonic()
    row_n    = 0
    pic_n    = 0
    last_pic = start   # first photo fires after one PHOTO_INTERVAL

    # Health flags persist across cycles: OLED always shows last-known state
    health = dict.fromkeys(
        ('scd41', 'bme280', 'ltr390', 'ads1115', 'pms5003', 'gps', 'mic'), False
    )

    # Re-open serial port after this many consecutive failures
    MAX_SERIAL_FAILS = 5
    gps_fails = 0
    pms_fails = 0
    oled_fail_streak = 0   # consecutive draw failures; triggers re-init at 3

    # ── Shutdown handler ──────────────────────────────────────────────────────
    running = [True]
    def _shutdown(sig, _frame):
        log.info('Signal %d received — shutting down', sig)
        running[0] = False

    signal.signal(signal.SIGINT,  _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    log.info('=' * 50)
    log.info('hatlogger START — %s', datetime.now().isoformat(timespec='seconds'))
    log.info('=' * 50)
    log.info('SCD41 needs %d s warm-up; MICS baseline for first %d s.',
             SCD41_WARMUP_S, MICS_BASELINE_END_S)

    # ── Main cycle ────────────────────────────────────────────────────────────
    cycle = 0
    while running[0]:
        # Monotonic fire time — prevents drift across long cycles
        fire_at  = start + cycle * SENSOR_INTERVAL
        sleep_s  = fire_at - time.monotonic()
        if sleep_s > 0:
            time.sleep(sleep_s)
        if not running[0]:
            break

        elapsed = time.monotonic() - start
        ts      = datetime.now()
        ts_iso  = ts.strftime('%Y-%m-%dT%H:%M:%S')
        warmed  = elapsed >= SCD41_WARMUP_S

        # Start with blanks; only populate on successful reads
        row               = {c: '' for c in CSV_COLUMNS}
        row['timestamp']  = ts_iso
        row['warmed_up']  = int(warmed)

        # ── SCD41: CO₂ + temperature + humidity ──────────────────────────────
        if scd:
            try:
                co2, s_t, s_rh = read_scd41(scd)
                row['scd41_co2_ppm'] = round(co2, 1)
                row['scd41_temp_c']  = round(s_t,  2)
                row['scd41_rh_pct']  = round(s_rh, 2)
                health['scd41'] = True
            except Exception as e:
                health['scd41'] = False
                log.warning('SCD41: %s', e)

        # ── BME280: temperature + humidity + pressure ─────────────────────────
        if bme:
            try:
                b_t, b_rh, b_p = read_bme280(bme)
                row['bme280_temp_c']       = round(b_t,  2)
                row['bme280_rh_pct']       = round(b_rh, 2)
                row['bme280_pressure_hpa'] = round(b_p,  2)
                health['bme280'] = True
            except Exception as e:
                health['bme280'] = False
                log.warning('BME280: %s', e)

        # ── LTR390: UV index + ambient light ─────────────────────────────────
        if ltr:
            try:
                uv_raw, uvi, lux = read_ltr390(ltr)
                row['ltr390_uv_raw']    = uv_raw
                row['ltr390_uvi']       = round(uvi, 3)
                row['ltr390_light_lux'] = round(lux, 2)
                health['ltr390'] = True
            except Exception as e:
                health['ltr390'] = False
                log.warning('LTR390: %s', e)

        # ── ADS1115 / MICS-6814: gas voltages (NO₂, CO, NH₃) ────────────────
        # Values are RELATIVE, not absolute ppm — MICS runs at 3.3 V (no dividers)
        if no2_ch is not None:
            try:
                n_v, n_r, c_v, c_r, h_v, h_r = read_ads(no2_ch, co_ch, nh3_ch)
                row['mics_no2_volt'] = round(n_v, 4)
                row['mics_no2_raw']  = n_r
                row['mics_co_volt']  = round(c_v, 4)
                row['mics_co_raw']   = c_r
                row['mics_nh3_volt'] = round(h_v, 4)
                row['mics_nh3_raw']  = h_r
                health['ads1115'] = True

                # Baseline: first MICS_BASELINE_END_S seconds of clean-air readings
                # Used later to convert relative voltages via datasheet curves
                if not baseline_closed:
                    bl_w.writerow([ts_iso, round(elapsed, 1),
                                   round(n_v, 4), n_r,
                                   round(c_v, 4), c_r,
                                   round(h_v, 4), h_r])
                    bl_fh.flush()
                    if elapsed >= MICS_BASELINE_END_S:
                        bl_fh.close()
                        baseline_closed = True
                        log.info('MICS baseline complete → %s', BASELINE_CSV)

            except Exception as e:
                health['ads1115'] = False
                # exc_info=True adds the full traceback so the real error is
                # visible in service.log, not just the exception message
                log.warning('ADS1115: %s', e, exc_info=True)

        # ── PMS5003: particulates PM1.0, PM2.5, PM10 ─────────────────────────
        if pms_ser:
            try:
                pm1, pm25, pm10 = read_pms(pms_ser)
                row['pms_pm1_0']  = pm1
                row['pms_pm2_5']  = pm25
                row['pms_pm10']   = pm10
                health['pms5003'] = True
                pms_fails = 0
            except Exception as e:
                health['pms5003'] = False
                pms_fails += 1
                log.warning('PMS5003 (fail #%d): %s', pms_fails, e)
                if pms_fails >= MAX_SERIAL_FAILS:
                    log.warning('Re-opening PMS5003 serial port')
                    try:    pms_ser.close()
                    except Exception: pass
                    pms_ser   = _try('PMS5003', _init_pms)
                    pms_fails = 0

        # ── GPS: lat/lon/alt/sats ─────────────────────────────────────────────
        if gps_ser:
            try:
                g_fix, g_lat, g_lon, g_alt, g_sats = read_gps(gps_ser)
                row['gps_fix']   = g_fix
                row['gps_lat']   = g_lat
                row['gps_lon']   = g_lon
                row['gps_alt_m'] = g_alt
                row['gps_sats']  = g_sats
                health['gps'] = True
                gps_fails = 0
            except Exception as e:
                health['gps'] = False
                gps_fails += 1
                log.warning('GPS (fail #%d): %s', gps_fails, e)
                if gps_fails >= MAX_SERIAL_FAILS:
                    log.warning('Re-opening GPS serial port')
                    try:    gps_ser.close()
                    except Exception: pass
                    gps_ser   = _try('GPS', lambda: serial.Serial(GPS_PORT, GPS_BAUD, timeout=0.2))
                    gps_fails = 0
        else:
            row['gps_fix'] = 0

        # ── Microphone: sound level (RMS + dBFS) ─────────────────────────────
        try:
            rms, dbfs = capture_mic()
            row['mic_rms']  = round(rms,  2)
            row['mic_dbfs'] = round(dbfs, 2)
            health['mic'] = True
        except Exception as e:
            health['mic'] = False
            log.warning('Mic: %s', e)

        # ── Camera: JPEG every PHOTO_INTERVAL seconds ─────────────────────────
        now_mono = time.monotonic()
        if camera and (now_mono - last_pic) >= PHOTO_INTERVAL:
            fname = f'photo_{ts.strftime("%Y-%m-%dT%H-%M-%S")}.jpg'
            try:
                camera.capture_file(str(PHOTO_DIR / fname))
                row['photo_file'] = fname
                pic_n   += 1
                last_pic = now_mono
                log.info('Photo: %s', fname)
            except Exception as e:
                log.warning('Camera: %s', e)

        # ── Health columns: 1=OK, 0=FAIL ─────────────────────────────────────
        for key in health:
            row[f'health_{key}'] = int(health[key])

        # ── Write CSV row ─────────────────────────────────────────────────────
        try:
            csv_w.writerow(row)
            csv_fh.flush()
            row_n += 1
            # Periodic fsync so data survives abrupt power loss (roughly every minute)
            if row_n % 6 == 0:
                os.fsync(csv_fh.fileno())
        except Exception as e:
            log.error('CSV write failed: %s', e)

        # ── OLED refresh + self-recovery ──────────────────────────────────────
        # draw_oled returns True on success, False on any I²C exception.
        # Three consecutive failures → re-init the SSD1306 object so a
        # transient glitch doesn't leave the display dark for the entire run.
        # If oled is None (initial init failed), attempt recovery every 30 cycles.
        if oled:
            ok = draw_oled(
                oled,
                now_str=ts.strftime('%H:%M:%S'),
                row_n=row_n,
                health=health,
                gps_fix=row.get('gps_fix', 0),
                gps_sats=row.get('gps_sats', ''),
                pic_n=pic_n,
                secs_since_pic=int(time.monotonic() - last_pic),
                warmed_up=warmed,
            )
            if ok:
                oled_fail_streak = 0
            else:
                oled_fail_streak += 1
                if oled_fail_streak >= 3:
                    log.warning('OLED: %d consecutive draw failures — re-initialising',
                                oled_fail_streak)
                    try:    oled.deinit()
                    except Exception: pass
                    oled = _try('OLED', lambda: _init_oled(i2c))
                    oled_fail_streak = 0
        elif cycle % 30 == 0:
            log.info('OLED: no display — attempting recovery re-init')
            oled = _try('OLED', lambda: _init_oled(i2c))
            oled_fail_streak = 0

        cycle += 1

    # ── Clean shutdown ────────────────────────────────────────────────────────
    log.info('Shutting down...')
    csv_path = csv_fh.name   # save before close; .name survives after close
    try:
        csv_fh.flush()
        os.fsync(csv_fh.fileno())
        csv_fh.close()
    except Exception:
        pass
    if row_n == 0:
        # No rows written (crashed before first cycle or stopped immediately).
        # Remove the header-only file so the data directory stays clean.
        try:
            Path(csv_path).unlink(missing_ok=True)
            log.info('CSV: no rows written — removed %s', csv_path)
        except Exception:
            pass
    if not baseline_closed:
        try:    bl_fh.close()
        except Exception: pass
    for ser in (gps_ser, pms_ser):
        try:    ser.close()
        except Exception: pass
    if camera:
        try:
            camera.stop()
            camera.close()
        except Exception: pass
    if oled:
        try:
            oled.fill(0)
            oled.show()
        except Exception: pass
    log.info('Done — %d rows logged.', row_n)


if __name__ == '__main__':
    main()
