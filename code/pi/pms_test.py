#!/usr/bin/env python3
"""
pms_test.py — one-shot PMS5003 frame reader.

Opens /dev/ttyUSB0, waits for one valid 32-byte frame, and prints
PM1.0 / PM2.5 / PM10 (atmospheric). Run this to confirm the sensor
and CP2102 adapter are working BEFORE starting hat_logger.py.

Usage (inside ~/hat-env):
    python3 /home/tgood112/pms_test.py

If this succeeds, the wiring and serial parsing are both correct.
If it fails, check the error message for the specific cause.
"""

import struct
import sys
import time

import serial

PORT    = '/dev/ttyUSB0'
BAUD    = 9600
TIMEOUT = 5.0   # seconds to wait for one valid frame after flush


def read_one_frame(ser):
    """
    Sync to 0x42 0x4D and return the validated 32-byte frame, or None on timeout.
    """
    deadline = time.monotonic() + TIMEOUT
    while time.monotonic() < deadline:
        b = ser.read(1)
        if not b:
            continue
        if b != b'\x42':
            continue
        b2 = ser.read(1)
        if b2 != b'\x4D':
            continue
        rest = ser.read(30)
        if len(rest) != 30:
            print(f'  [short read: {len(rest)}/30 bytes — retrying]', flush=True)
            continue
        frame     = b'\x42\x4D' + rest
        cs_calc   = sum(frame[:30])
        cs_stored = struct.unpack('>H', frame[30:32])[0]
        if cs_calc != cs_stored:
            print(f'  [checksum fail: calc={cs_calc} stored={cs_stored} — retrying]',
                  flush=True)
            continue
        return frame
    return None


def main():
    print(f'Opening {PORT} at {BAUD} baud (exclusive)...')
    try:
        ser = serial.Serial(PORT, BAUD, timeout=2.0, exclusive=True)
    except serial.SerialException as e:
        print(f'\nERROR: {e}')
        print('Most likely cause: another process (e.g. `cat`) is holding the port.')
        print('Kill it with:  sudo fuser -k /dev/ttyUSB0')
        sys.exit(1)

    print('Flushing stale buffer...')
    ser.reset_input_buffer()
    print(f'Waiting up to {TIMEOUT:.0f} s for a valid PMS5003 frame...\n')

    frame = read_one_frame(ser)
    ser.close()

    if frame is None:
        print('ERROR: No valid frame received.')
        print()
        print('Checklist:')
        print('  1. PMS5003 VCC → Pi 5V? (the fan needs 5 V)')
        print('  2. PMS5003 TX → CP2102 RXD? (data flows sensor→Pi, not the reverse)')
        print('  3. CP2102 plugged into Pi USB *data* port (the one labeled USB, not PWR)?')
        print('  4. Wait 30 s after power-on for fan spin-up before testing.')
        print('  5. Run:  ls /dev/ttyUSB*  — the adapter must appear before this script.')
        sys.exit(1)

    # Frame layout (Plantower datasheet):
    #   [4-9]   PM1.0 / PM2.5 / PM10  CF=1 standard
    #   [10-15] PM1.0 / PM2.5 / PM10  atmospheric  ← what hat_logger.py logs
    pm1_cf,  pm25_cf,  pm10_cf  = struct.unpack('>HHH', frame[4:10])
    pm1_atm, pm25_atm, pm10_atm = struct.unpack('>HHH', frame[10:16])

    print('=== PMS5003 frame OK ===')
    print()
    print('  Atmospheric (what gets logged):')
    print(f'    PM1.0  = {pm1_atm:>4} µg/m³')
    print(f'    PM2.5  = {pm25_atm:>4} µg/m³')
    print(f'    PM10   = {pm10_atm:>4} µg/m³')
    print()
    print('  CF=1 standard (for reference):')
    print(f'    PM1.0  = {pm1_cf:>4} µg/m³')
    print(f'    PM2.5  = {pm25_cf:>4} µg/m³')
    print(f'    PM10   = {pm10_cf:>4} µg/m³')
    print()
    print('Raw 32-byte frame:')
    print('  ' + ' '.join(f'{b:02X}' for b in frame))
    print()
    print('Parsing confirmed — hat_logger.py PMS5003 section should work.')


if __name__ == '__main__':
    main()
