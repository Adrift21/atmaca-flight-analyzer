# ATMACA Flight Analyzer – Analysis Rules

This document defines how a flight log becomes the normalized flight data, the events and the success-criteria
results. Every number mentioned here is a constant in `config.py`; [ARCHITECTURE.md](ARCHITECTURE.md) describes how
the code is organised.

## 1. Parameters and limits

- **Parameters** describe what was loaded on the drone for one flight. They can differ per flight and are edited in
  the sidebar; the defaults are `config.DEFAULT_PARAMS`: fence radius R = 50 m, fence height H = 80 m, release
  margin m = 15 m, breach confirmation time 1.0 s, battery capacity C = 3000 mAh, landing reserve r = 0.20, landing
  allowance L = 150 mAh, return cost k = 0.9 mAh/m, battery warning time 5 s.
- **Limits** are the project's success criteria (`SC2_…` … `SC8_…` in `config.py`). They are fixed by the
  requirements and do not change from flight to flight.

Battery-RTH threshold: **T(d) = C·(1 − r) − L − k·d** (mAh), where d is the distance from home in metres
(`metrics.battery_threshold`).

## 2. Normalized flight data

One row every 0.1 s (`config.SAMPLE_RATE_HZ` = 10), one flight per table.

| Column | Unit / values | Meaning |
|---|---|---|
| `time_s` | s | time since arming |
| `armed` | 0/1 | motors armed |
| `lat`, `lon` | degrees | GNSS position |
| `alt_m` | m | altitude above the take-off point |
| `ground_speed_ms` | m/s | GNSS ground speed |
| `vbat_v` | V | battery voltage |
| `current_a` | A | battery current |
| `mah_drawn` | mAh | charge used since arming |
| `flight_mode` | EASY, NORMAL, SPORT, RTH, LAND | ATMACA flight mode |
| `rth_reason` | "", PILOT, FENCE, BATTERY, FAILSAFE | why an RTH is active (empty if unknown) |
| `failsafe` | 0/1 | INAV failsafe active |
| `rc_link_ok` | 0/1 | valid RC frames received |
| `sticks_centered` | 0/1 | all sticks in their centre band |
| `gps_sats` | count | satellites |

The loader adds `home_lat` / `home_lon` (kept in every row), `x_m` / `y_m` (metres east / north of home, using an
equirectangular approximation) and `dist_m` (horizontal distance to home). Home is the `GPS_home` position of the
log when present, otherwise the first row with a valid GPS fix.

## 3. Loading flights

### 3.1 Normalized CSV

A CSV with a `time_s` column is already normalized (the synthetic samples in `samples/`); it is read as it is.

### 3.2 INAV blackbox logs

- A `.TXT` / `.BBL` log is decoded once with INAV blackbox-tools 9.0.0 (`blackbox_decode --merge-gps`) into
  `decoded/<log file name>/` in the user's folder (`data/<user>/`). The decoder writes one CSV per arming; the user picks the flight. It exits with code 0
  even when it finds no flight, so the loader checks whether CSV files were written.
- The decoder headers used are listed in `config.COLUMN_MAP` (e.g. `time (us)`, `vbat (V)`, `amperage (A)`,
  `navPos[2]`, `BaroAlt (cm)`, `flightModeFlags (flags)`, `failsafePhase (flags)`, `rxSignalReceived`,
  `GPS_coord[0]`, `GPS_speed (m/s)`, `GPS_home_lat`). Missing columns are reported in the "Data" section of the page.
- Conversion rules:
  - `time_s` = (`time` in µs − first value) / 1,000,000.
  - Resampling to 10 Hz: the first row of every 0.1 s bin is kept; GPS columns are forward-filled because GPS
    updates more slowly than the main frames.
  - `alt_m` = (`navPos[2]` − its first value) / 100, or the same with `BaroAlt` when `navPos[2]` is missing.
  - `mah_drawn`: the flight controller logs no mAh field. The decoder adds an `energyCumulative (mAh)` column that it
    integrates from the logged current; the analyzer integrates the same current itself,
    `mah += current_a × dt_s / 3.6`, and both give the same value.
  - `flight_mode` from the `flightModeFlags` text (e.g. `ARM|ANGLE|NAVPOSHOLD`) with `config.MODE_RULES`:
    NAVRTH → RTH, NAVPOSHOLD → EASY, ANGLE → NORMAL, none of them → SPORT (acro). Whole flag names are compared,
    so `FPVANGLEMIX` is not `ANGLE`. Two overrides follow, in this order:
    - `failsafePhase` = `RETURN_TO_HOME` → RTH (INAV writes no NAVRTH flag during a failsafe RTH);
    - EASY with the throttle `rcData[3]` at 1347 ± 3 µs → LAND (the SF landing button; 1347 µs belongs to EdgeTX
      CH3 MAX −30 %, 1382 µs to −23 %).
  - `armed` = 1 when the flag name `ARM` is in `flightModeFlags` (whole names, so `PREARM` does not count); the log
    goes on for a few seconds after disarming.
  - `failsafe` = 1 when `failsafePhase` is not `IDLE`; `rc_link_ok` = `rxSignalReceived`.
  - `sticks_centered` = 1 when roll, pitch and yaw (`rcData[0..2]`) are within ±30 µs of 1500 µs and the throttle
    (`rcData[3]`) is within ±50 µs (EASY treats the throttle centre as "hold altitude").
  - Positions from `GPS_coord[0]` / `[1]`, `ground_speed_ms` from `GPS_speed`, `gps_sats` from `GPS_numSat`.
  - `rth_reason` is empty; it is inferred from the events (section 4).
  - Rows before the first valid GPS position (lat and lon not 0) are dropped, because INAV writes 0 until the first
    fix.

### 3.3 Files that are not analysed

The page shows a message instead of the analysis (and the column report, when the file is CSV text) for:

- a file that is empty or not CSV text;
- a CSV without a column the analysis needs (`config.COLUMN_MAP` for decoder CSVs, `config.NORMALIZED_COLUMNS`
  for normalized ones);
- a flight without any valid GPS fix;
- a flight in which the motors were never armed after the first GPS fix (the decoder writes such "flights" when
  the flight controller starts logging without arming);
- a flight with only one row after the first GPS fix;
- a blackbox log in which the decoder finds no flight.

## 4. Events

`events.find_events(df, params)` runs one detector per event kind and returns all events sorted by time. A detector
compares each row with the previous one, so an event gets the time of the first row after a change.

| Event | Rule |
|---|---|
| ARM / DISARM | the first row; the row where `armed` changes 1 → 0 |
| MODE | `flight_mode` differs from the previous row; detail = the new mode |
| RTH_START | `flight_mode` becomes RTH; detail = `rth_reason` of that row, or the inferred reason + " (inferred)" |
| LINK_LOST / LINK_RESTORED | `rc_link_ok` 1 → 0 / 0 → 1 |
| FAILSAFE_START / FAILSAFE_END | `failsafe` 0 → 1 / 1 → 0 |
| FENCE_BREACH | `dist_m` > R continuously for the confirmation time; time = first exceeding row + confirmation time. The exceedance starts only in EASY (`config.FENCE_MODES`); a change to RTH does not reset the count, so a fence RTH that starts at once is still found; NORMAL, SPORT and LAND reset it |
| FENCE_RELEASE | the first change to EASY after an RTH_START with reason FENCE |
| ALTITUDE_BREACH | `alt_m` > H continuously for the confirmation time, with the same mode rule (information only) |

**RTH reason inference** (only when the log has no reason, i.e. real INAV logs), in this order:

1. `failsafe` = 1 → FAILSAFE;
2. the row before the RTH is not in EASY → PILOT (the fence works only in Guest/EASY and the battery RTH only in
   EASY);
3. `mah_drawn` ≥ T(d) − 20 mAh (`config.BATTERY_REASON_TOLERANCE_MAH`) → BATTERY;
4. `dist_m` > R → FENCE;
5. otherwise PILOT.

## 5. Metrics

`metrics.compute_metrics(df, events, params)` returns the rows of the success-criteria table. A row is N/A when
the flight did not test the criterion, and INFO when it has a value but no limit.

| Function | Criterion | Definition | Limit |
|---|---|---|---|
| `hover_drift` | SC-2 | Hover segments: consecutive armed rows in EASY with the sticks centred, at least 20 s long. The longest one must last at least 60 s, else N/A. Hold point = position and altitude at the segment start; from 2 s after the start to the end: horizontal distance to the hold point (RMS and maximum) and altitude difference (RMS). | RMS ≤ 1.5 m, max ≤ 3 m, altitude RMS ≤ 1 m |
| `landing_error` | SC-3 | Only for an RTH that landed (`rth_landed`): an RTH_START at or before the last armed row, that row in RTH and its ground speed ≤ 5 m/s (faster is a crash). Value: `dist_m` of the last armed row. | ≤ 3 m |
| `failsafe_response` | SC-4 | The first RTH_START with reason FAILSAFE and the last LINK_LOST at or before it (a weak link flickers); response = RTH start − that link loss. Information rows: link restored (first row after the RTH start with `rc_link_ok` = 1) and control regained (first row after the RTH start whose mode is not RTH or LAND). | ≤ 2 s |
| `battery_rth` | SC-5 | The first RTH_START with reason BATTERY; trigger = RTH start − warning time, taken at the nearest row; error = mAh at the trigger − T(d of that row); remaining = C − mAh of the last row. | \|error\| ≤ 50 mAh; remaining ≥ 20 % of C |
| `fence` | SC-6 | N/A without a FENCE_BREACH (e.g. flights in NORMAL). First exceed = breach time − confirmation time; fence RTH = first RTH_START with reason FENCE at or after the first exceed; response = fence RTH − breach time (a breach without a fence RTH fails: "Fence response (no fence RTH)"); release = first FENCE_RELEASE after the fence RTH; episode = first exceed … release (or end of flight); horizontal overshoot = max `dist_m` in the episode − R; vertical overshoot = max(0, max `alt_m` in the episode − H). | response ≤ 1 s; overshoot ≤ 15 m horizontally, ≤ 5 m vertically |
| `return_cost` | – | Only for an RTH that landed, measured on that RTH (the last RTH_START before the touchdown): climb end = first RTH row faster than 1 m/s; descent start = first later row more than 0.05 m lower than the previous one; k = (mAh at descent start − mAh at climb end) / `dist_m` at climb end. | info |
| `endurance` | SC-8 | Only for flights of at least 600 s that contain EASY, else N/A: armed NORMAL or SPORT time after the first EASY row (arming is in NORMAL), and the charge left. | 0 s; ≥ 20 % of C |

`metrics.summary` gives the summary cards: flight time, maximum distance, maximum altitude, mAh used, remaining
% = (C − last mAh) / C, start voltage (first row), minimum voltage and minimum satellites. "Remaining %" assumes
a full battery at take-off.

## 6. Known limitations

- INAV does not log the reason for an RTH; for real logs it is inferred (section 4) and marked "(inferred)".
- The blackbox records only `rcData[0..3]`, so the fence switch is not in the log. A flight in EASY with the fence
  switched off that goes beyond R is still counted as a breach; fence tests (SC-6) are flown with the Guest model.
- The current sensor and the flight-controller voltage have not been compared with the charger yet.
- `SF_LAND_THROTTLE_US` depends on the EdgeTX landing-speed setting.
- Times have the resolution of the normalized data (0.1 s).
- Map tiles come from OpenStreetMap and need internet; `config.MAP_STYLE = "white-bg"` draws the path without
  tiles.
