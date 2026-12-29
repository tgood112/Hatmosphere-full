#!/usr/bin/env python3
"""
ads_test.py — standalone ADS1115 / MICS-6814 verification.

Initialises the ADS1115 at 0x48, reads A0/A1/A2 once each, and prints
raw counts and voltage for every channel. Run this BEFORE hat_logger.py
to confirm the ADC reads independently of the main loop.

Usage (inside ~/hat-env):
    python3 /home/tgood112/ads_test.py

If a step fails, the full traceback is printed so the exact error is visible.
Compare with hat_logger.py: the library calls here are identical to
_init_ads() and read_ads(), so if this passes, the main script should too.
"""

import sys
import traceback

print("Step 1: importing libraries...", flush=True)
try:
    import board
    import busio
    from adafruit_ads1x15.ads1115 import ADS1115
    from adafruit_ads1x15.analog_in import AnalogIn
    print("  imports OK", flush=True)
except Exception:
    print("\nIMPORT FAILED — check that the venv is activated and libraries installed:")
    print("  pip install adafruit-circuitpython-ads1x15 adafruit-blinka")
    traceback.print_exc()
    sys.exit(1)

print("\nStep 2: opening I2C bus (board.SCL / board.SDA)...", flush=True)
try:
    i2c = busio.I2C(board.SCL, board.SDA)
    print("  I2C bus OK", flush=True)
except Exception:
    print("\nI2C BUS FAILED — is 'dtparam=i2c_arm=on' in /boot/firmware/config.txt?")
    traceback.print_exc()
    sys.exit(1)

print("\nStep 3: initialising ADS1115 at 0x48, gain=1 (±4.096 V)...", flush=True)
try:
    ads = ADS1115(i2c, address=0x48)
    ads.gain = 1   # P0-P3 constants live on the class, not the module
    print("  ADS1115 object created", flush=True)
except Exception:
    print("\nADS1115 INIT FAILED — device responded on i2cdetect but init threw:")
    traceback.print_exc()
    sys.exit(1)

print("\nStep 4: creating AnalogIn channel objects...", flush=True)
try:
    no2_ch = AnalogIn(ads, 0)   # A0 = MICS NO₂
    co_ch  = AnalogIn(ads, 1)   # A1 = MICS CO
    nh3_ch = AnalogIn(ads, 2)   # A2 = MICS NH₃
    print("  channel objects created (no hardware read yet)", flush=True)
except Exception:
    print("\nAnalogIn CREATION FAILED:")
    traceback.print_exc()
    sys.exit(1)

print("\nStep 5: reading each channel (one hardware read per channel)...", flush=True)

_ADS_PGA_V   = 4.096
_ADS_MAX_CNT = 32767

def _counts_to_volts(raw):
    return raw * _ADS_PGA_V / _ADS_MAX_CNT

channels = [
    ('NO2 (A0)', no2_ch),
    ('CO  (A1)', co_ch),
    ('NH3 (A2)', nh3_ch),
]

all_ok = True
for label, ch in channels:
    try:
        raw = ch.value                   # one I2C transaction
        volts = _counts_to_volts(raw)    # local computation, no extra read
        print(f"  MICS {label}: raw={raw:>6}  voltage={volts:.4f} V", flush=True)
    except Exception:
        print(f"\n  MICS {label}: READ FAILED —")
        traceback.print_exc()
        all_ok = False

print()
if all_ok:
    print("All channels read OK.")
    print("The ADS1115 and MICS-6814 wiring is good; hat_logger.py should work.")
else:
    print("One or more channel reads failed. See traceback above for the exact error.")
    print()
    print("Common causes:")
    print("  - I2C clock stretching: ADS1115 briefly holds SCL during conversion.")
    print("    If another sensor just used the bus, there may be a brief contention.")
    print("    Try running this script with no other sensors powered.")
    print("  - Blinka I2C lock not released: try power-cycling the Pi and running again.")
    print("  - Library version mismatch: pip show adafruit-circuitpython-ads1x15")
