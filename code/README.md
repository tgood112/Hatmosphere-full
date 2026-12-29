# Code

Every script in the project, in the order the data moves through them.

```
Pi hat  ->  organize.py  ->  correct_data.py  ->  maps, dashboard, demo
                         \-> place_souza.py, yatto_reconstruction_method.py (walks with no GPS fix)
```

| Step | File | What it does |
| --- | --- | --- |
| 1. Collect | [`pi/hat_logger.py`](pi/hat_logger.py) | Runs on the Pi. Reads every sensor every 10 seconds, writes one CSV row per cycle, takes a photo every 60 seconds, and drives the OLED status screen. |
| | [`pi/hatlogger.service`](pi/hatlogger.service) | systemd unit that starts the logger at boot. |
| | [`pi/pms_test.py`](pi/pms_test.py), [`pi/ads_test.py`](pi/ads_test.py) | Bench tests for the particle sensor and the analog-to-digital converter. |
| 2. Organize | [`organize.py`](organize.py) | Sorts the raw files by run and fixes timestamps from the Pi's clock. |
| 3. Correct | [`correct_data.py`](correct_data.py) | Humidity correction for PM2.5 (EPA/Barkjohn 2021), gas readings as percent change from a rolling baseline, and flags for saturated readings. Writes a new `_analysis.csv` and never changes the raw file. |
| 4. Place | [`yatto_reconstruction_method.py`](yatto_reconstruction_method.py) | Joins the eight Yatto waypoints into a track and times it against the photos. The GPS never got a fix on that walk. |
| | [`place_souza.py`](place_souza.py) | Spreads the Souza readings along a 30 m line around the one known point. It does not reconstruct a route. |
| 5. Demonstrate | [`demo/`](demo/) | Runs the real correction code on one walk and checks its output against the file behind the published map. See [`demo/README.md`](demo/README.md). |

Each script has a docstring at the top that says what it does and what it assumes. The file paths inside the processing scripts point to the folders on the machine where the data was processed, so they are for reading, not for running elsewhere. The demo is self-contained and runs anywhere.

The same scripts are shown as readable pages at https://tgood112.github.io/Hatmosphere-full/code/

[`demo/correct_data.py`](demo/correct_data.py) is an identical copy of [`correct_data.py`](correct_data.py), kept so the demo folder runs on its own.
