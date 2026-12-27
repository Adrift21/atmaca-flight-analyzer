# ATMACA Flight Analyzer – Architecture

This document describes how the analyzer is built. The exact analysis rules (data model, loading, events and
metrics) are in [ANALYSIS_RULES.md](ANALYSIS_RULES.md).

## 1. Purpose

ATMACA is a GPS-assisted, safety-focused 5-inch FPV drone running INAV 9.1. Its safety functions (geofence with
release margin, distance-dependent battery RTH, failsafe RTH, position hold) must be shown to work. The analyzer is
a local web page: every user signs in, uploads their blackbox logs and analyses one flight at a time. The page shows
the flight, lists its events and checks the success criteria SC-2 … SC-8 against limits from the RAD. An admin sees
all users and their flights.

The main design goal is that the code stays small, flat and easy to review and change. Therefore the program uses
plain functions and no classes except four dataclasses, every constant lives in one file, and the only stored state
is one small SQLite table of accounts plus one folder of flight files per user.

## 2. Data flow

```mermaid
flowchart LR
    UP["upload<br/>(loader.save_upload)"] --> DIR["user's folder in data/<br/>.TXT, .BBL, .CSV"]
    DIR -->|"blackbox log<br/>blackbox_decode.exe<br/>(loader.flights_in_file)"| DEC["decoder CSV<br/>one per flight"]
    DIR -->|"normalized CSV"| LOAD
    DEC --> LOAD["loader.load_flight"]
    LOAD --> DF["DataFrame<br/>10 Hz, normalized"]
    PAR["Params<br/>(sidebar)"] --> EV
    PAR --> MET
    DF --> EV["events.find_events"] --> EVL["list[Event]"]
    DF --> MET["metrics.compute_metrics"]
    EVL --> MET --> MEL["list[Metric]"]
    DF --> CH["charts<br/>map, time charts, tables"]
    EVL --> CH
    MEL --> CH
    CH --> APP["app.py<br/>the page"]
```

Every user action (choosing a file, changing a parameter, moving the time cursor) makes Streamlit run `app.py`
again from top to bottom. Only the loading of a file is cached (`@st.cache_data`, keyed by path and modification
time) and a blackbox log is decoded only once (its output in `data/<user>/decoded/<log file name>/` is reused).
Events, metrics and figures are recomputed on every run; a flight has only about 6,000 rows, so this takes a
fraction of a second.

## 3. Pages and accounts

```mermaid
flowchart LR
    W["Welcome page<br/>sign in / create an account"] -->|"users.sign_in<br/>users.sign_up"| R{role}
    R -->|user| U["Analysis page<br/>own flights only"]
    R -->|admin| P["Admin panel<br/>all users and files"]
    P -->|Open| A["Analysis page<br/>any user's flight"]
```

- **Session**: the page starts with the welcome page. After sign-in the account id is kept in `st.session_state`;
  every run reads the account again (`users.get_user`), so a deleted account is signed out at its next click.
  Refreshing the browser starts a new session and shows the welcome page again (Streamlit cannot set cookies;
  staying signed in would need an external login provider).
- **Accounts**: one SQLite table `users` (id, name, role, folder, password_hash, created) in `data/users.db`,
  used through Python's `sqlite3` (no server, no ORM). `users.setup()` runs at every start and creates the table if
  it is missing. Only when the table has no account yet does it create the demo accounts of `config.INITIAL_USERS`
  and copy their flights from `samples/`; deleted demo accounts therefore do not come back. When `samples/` is
  missing (a copy of the source code without data files), `tools/synthlog.py` makes the samples again first.
- **User names**: 3 to 40 characters, letters, digits, spaces and `.-'` (no Markdown signs). The folder name is the
  name in lower-case ASCII (Turkish letters transliterated, e.g. `Umut Can Ünlü` → `umut-can-unlu`). It is unique
  and is the key at sign-in, so `umut can unlu` signs in to the same account.
- **Roles**: every sign-up gets the role `user`. The only admin is created at the first start; it cannot be deleted,
  and the admin cannot create accounts.
- **Passwords**: at least 8 characters, stored only as a salted scrypt hash `n$r$p$salt$hash` (16-byte random salt,
  cost `config.SCRYPT_COST`, stored with each hash so that it can be raised later) and compared with
  `hmac.compare_digest`. Nobody can read a password. A user changes their own password in the sidebar (current
  password first). The admin resets a user's password to a random 10-character one, which the panel shows once.
  `python tools/reset_password.py <user name>` sets a new password from the command line on this computer (for the
  admin's own forgotten password).
- **Files**: every user has the folder `data/<folder name>/`; uploads go there. `loader.save_upload` keeps only the
  file name; the same content uploaded again is reused, a different file with an existing name is saved as
  `name (2).TXT`. Deleting a file also deletes its decoder output. Deleting an account deletes its folder first and
  then its table row, so a failure leaves the account and never files without an owner.
- **Admin panel**: the number of users and flight files, a table of the users with their files, and for one chosen
  user: open a flight (on the analysis page), delete a file, reset the password, delete the account. Every deletion
  and reset asks for confirmation in a box under the button (`app.show_confirmation`).
- **Limitations**: no lock-out after wrong passwords. Streamlit listens on all network interfaces, so other devices
  in the same network can open the page at `http://<IP of this computer>:8501`.

## 4. Modules

There are no import cycles. In the order `models, config, geo, tools/synthlog, users, loader, metrics, events, charts, app` every
module imports only modules to its left.

| File | Responsibility | Public functions |
|---|---|---|
| `app.py` | The pages: welcome page (sign-in, sign-up), account box in the sidebar (sign-out, password change), analysis page (file choice and upload, parameters, cards, cursor, map, criteria table, charts, events, data section), admin panel. Layout only, the only module that imports Streamlit. | `show_welcome_page`, `show_account`, `choose_flight`, `params_from_sidebar`, `show_analysis`, `show_own_flights`, `show_admin_panel`, `show_any_flight`, `show_confirmation`, `load_flight_cached`, `show_column_report` |
| `config.py` | All constants: paths, decoder settings, user and password rules, demo accounts, column map, mode rules, default parameters, success limits, analysis rules, colours and sizes. | – |
| `models.py` | The four dataclasses. | `Params`, `Event`, `Metric`, `User` |
| `users.py` | Accounts: the SQLite table, demo accounts at the first start (with `samples/` made again if it is missing), sign-up and sign-in, password hashing, change and reset, deleting an account with its folder. | `setup`, `sign_up`, `sign_in`, `change_password`, `reset_password`, `set_password`, `check_new_password`, `create_user`, `find_user`, `get_user`, `list_users`, `delete_user`, `folder_name`, `folder_of`, `hash_password`, `password_matches` |
| `loader.py` | File → normalized 10 Hz DataFrame; running the decoder; saving and deleting a user's files; column report. | `list_log_files`, `save_upload`, `delete_log_file`, `decoded_folder`, `flights_in_file`, `decode_blackbox`, `load_flight`, `read_csv`, `drop_rows_before_gps_fix`, `find_home`, `first_fix_number`, `nearest_row`, `normalize_decoder_csv`, `normalized_columns`, `mode_from_flags`, `is_armed`, `sticks_centered`, `column_report` |
| `geo.py` | Degrees ↔ metres around home (equirectangular), circle points. | `to_xy_m`, `circle_latlon`, `meters_per_deg_lon` |
| `events.py` | DataFrame → sorted list of events, one small detector per event kind; RTH reason inference. | `find_events`, `transitions`, `mode_changes`, `rth_starts`, `infer_rth_reason`, `limit_breaches`, `fence_releases` |
| `metrics.py` | DataFrame + events + Params → metric rows: summary cards, SC-2 … SC-8, measured return cost. | `compute_metrics`, `summary`, `battery_threshold`, `hover_segments`, `rth_landed`, `first_event`, `last_event`, `last_armed_row`, one function per criterion |
| `charts.py` | Plotly figures and display tables. | `map_figure`, `time_chart` and six chart functions, `criteria_table`, `events_table`, `result_style` |
| `tools/reset_password.py` | Command line: a new password for any account. | `main` |
| `tools/synthlog.py` | Generator of the synthetic sample flights in `samples/` with their ground truth; makes them again when they are missing. | `ensure_samples`, `base_flights`, `user_flights` |

## 5. Data model

```mermaid
classDiagram
    class Params {
        float fence_radius_m
        float fence_height_m
        float release_margin_m
        float confirm_s
        float capacity_mah
        float reserve
        float landing_allowance_mah
        float return_cost_mah_per_m
        float warning_s
    }
    class Event {
        float time_s
        str kind
        str detail
        float lat
        float lon
    }
    class Metric {
        str criterion
        str name
        float value
        str unit
        str limit
        bool passed
    }
    class User {
        int id
        str name
        str role
        str folder
        str created
    }
    class FlightDataFrame {
        time_s, armed, lat, lon, alt_m
        ground_speed_ms, vbat_v, current_a, mah_drawn
        flight_mode, rth_reason, failsafe, rc_link_ok
        sticks_centered, gps_sats
        derived home_lat, home_lon, x_m, y_m, dist_m
    }
    User --> FlightDataFrame : files in data/folder
    FlightDataFrame --> Event : events.find_events
    FlightDataFrame --> Metric : metrics.compute_metrics
    Event --> Metric
    Params --> Event
    Params --> Metric
```

- **Params**: the safety parameters that were loaded on the drone for this flight. They are entered in the
  sidebar and start from `config.DEFAULT_PARAMS`. They are different from the **limits** (`SC…` constants in
  `config.py`), which are the project's fixed success criteria.
- **Event**: `kind` is one of ARM, DISARM, MODE, RTH_START, LINK_LOST, LINK_RESTORED, FAILSAFE_START,
  FAILSAFE_END, FENCE_BREACH, FENCE_RELEASE, ALTITUDE_BREACH.
- **Metric**: `value` and `passed` are `None` when the flight did not test the criterion (shown as N/A). A row
  with a value but without a limit is an information row (shown as INFO).
- **User**: one row of the `users` table without the password hash. `role` is `admin` or `user`; `folder` is the
  name of the user's folder in `data/` and the unique key at sign-in.
- **Normalized DataFrame**: one row every 0.1 s; the columns and units are listed in ANALYSIS_RULES.md, section 2.
  The loader adds `home_lat`/`home_lon` (kept in every row), `x_m`/`y_m` (metres east/north of home) and `dist_m`.

## 6. Events and metrics

The definitions are in [ANALYSIS_RULES.md](ANALYSIS_RULES.md), sections 4 (events) and 5 (metrics).
Implementation notes:

- A detector compares each row with the previous one, so an event gets the time of the **first row after** a
  change. The synthetic samples record the last row before the change, hence results such as the fence response
  can be 0.1 s longer than the ground truth (within the test tolerance of 0.15 s).
- FENCE_BREACH and ALTITUDE_BREACH are reported at first exceeding row + confirmation time. The exceedance must
  start in EASY (`config.FENCE_MODES`; the fence works only in Guest/EASY); a change to RTH does not reset the count,
  so a fence RTH that starts at once is still found; NORMAL, SPORT and LAND reset it. Flights in NORMAL therefore
  have no fence breach and SC-6 is N/A.
- The RTH reason comes from the log's `rth_reason` column (synthetic samples) or is inferred and marked
  "(inferred)" (real INAV logs): FAILSAFE if the failsafe is active; PILOT if the row before the RTH is not in EASY
  (fence and battery RTH exist only in EASY); then BATTERY → FENCE → PILOT.
- Limitation: the fence switch (SB / CH7) is not in the blackbox log (only `rcData[0..3]`). An Owner flight in EASY
  with the fence switched off that goes beyond R is still counted as a breach; SC-6 flights are flown with the Guest
  model.
- SC-3 and the measured k need an RTH that landed (`rth_landed`: the last armed row is in RTH and touches down at
  ≤ 5 m/s; faster is a crash). k is measured from the last RTH start, the RTH that landed.
- SC-4 counts from the **last** link loss before the failsafe RTH: a weak link flickers several times.
- SC-6: a confirmed breach that is not followed by a fence RTH fails the response row ("Fence response (no fence
  RTH)").
- SC-8 counts armed NORMAL/SPORT rows only after the first EASY row (arming is in NORMAL) and is N/A without EASY.
- The summary cards come from `metrics.summary()` (flight time, maximum distance and altitude, used and remaining
  charge, start and minimum voltage, minimum satellites); they are not part of `compute_metrics()` so that the
  criteria table does not repeat them.
- A file that cannot be analysed (empty or not a CSV text, columns missing, never armed after the first GPS fix,
  only one row) gives a message on the page instead of an error (ANALYSIS_RULES.md, section 3.3).
- Result texts: PASS, FAIL, N/A (not tested) and INFO (information row).

## 7. External interfaces

| Interface | How it is used |
|---|---|
| INAV blackbox-tools 9.0.0 `blackbox_decode.exe` (GPL-3.0) | Run as a separate program with `subprocess.run` on a copy of the log in `data/<user>/decoded/<log file name>/`, with `--merge-gps` (GPS fields, `GPS_home_lat` and `GPS_home_lon` in the main CSV; default units µs, V, A, cm, m/s and flag names). It writes `<log>.01.csv`, `<log>.02.csv` … (one per flight) next to its input; the copy is deleted afterwards. It exits with code 0 even when it finds no flight, so the loader checks whether CSV files were written. The binary is not committed (`tools/bin/` is ignored). |
| Decoder CSV headers | `config.COLUMN_MAP`: field name plus `" (unit)"` for converted fields, e.g. `time (us)`, `vbat (V)`, `amperage (A)`, `BaroAlt (cm)`, `flightModeFlags (flags)`, `GPS_speed (m/s)`. Verified with the first ATMACA bench log (2026-10-20). INAV writes lat = lon = 0 until the first GPS fix; the loader drops those first rows. |
| INAV flight-mode flags | `config.MODE_RULES`: `NAVRTH` → RTH, `NAVPOSHOLD` → EASY, `ANGLE` → NORMAL, none → SPORT (names as the decoder prints them, e.g. `ARM|ANGLE|NAVPOSHOLD`; verified; whole names only, so `FPVANGLEMIX` is not `ANGLE`). `armed` is 1 when the whole name `ARM` is in the text (`config.ARMED_FLAG`), because the log goes on for a few seconds after disarming. A failsafe RTH has no `NAVRTH` flag: it is recognised by `failsafePhase` = `RETURN_TO_HOME`. EASY with the throttle at 1347 ± 3 µs (the SF landing button, EdgeTX CH3 MAX −30 %) is LAND. |
| Charge (mAh) | The FC logs no mAh field. The decoder adds `energyCumulative (mAh)`, integrated from the logged current; the analyzer integrates the same current itself (`mah += A × s / 3.6`) and gets the same value. |
| SQLite (Python's `sqlite3`) | `data/users.db`, one table `users`. Every query opens and closes its own connection (`contextlib.closing`), so the file is never left open. |
| OpenStreetMap tiles | Loaded by the browser through Plotly's map (`map_style="open-street-map"`); without internet the path is drawn on an empty background (`config.MAP_STYLE = "white-bg"`). |
| File system | `samples/` (synthetic flights with ground truth, read only; the demo accounts get copies), `data/users.db` (accounts), `data/<user>/` (the user's logs and uploads), `data/<user>/decoded/` (decoder output). `data/` is not committed. |

## 8. Test approach

- **pytest**, only through the public functions (the tests also show how to call them). Tests that need accounts
  or files work in their own temporary `data/` folder. `tests/conftest.py` makes `samples/` again when it is
  missing; the tests on the cuts of real flights in `tests/fixtures/` are skipped, with the reason, when it is.
- `tests/test_metrics.py`: every value in `samples/*.truth.json` (hover drift, fence, battery RTH, failsafe,
  landing error, return cost) within fixed tolerances (0.05 m, 0.15 s, 3 mAh, 0.02 mAh/m), PASS/FAIL cases and N/A
  cases. The tests use the fixed parameters the samples were generated with, not the sidebar defaults.
- `tests/test_events.py`: event times of `guest_fence` and `failsafe_rth`, the RTH reason rules (also on
  hand-written rows), the fence breach that starts only in EASY, the altitude breach.
- Cuts of five real flights of November 2026 in `tests/fixtures/` (source in a comment of each test file):
  failsafe RTH after a flickering link (SC-4 0.6 s), pilot RTH in NORMAL ending in a crash (no breach, SC-3 and k
  N/A), an RTH that lands 6.3 m from home (k 0.86), a cancelled RTH, and the SF landing button (LAND).
- `tests/test_loader.py`: the samples load with all columns at 10 rows per second; `mode_from_flags` and
  `is_armed`; resampling, mAh integration (against the decoder's `energyCumulative`), the dropped rows before the
  first GPS fix, the rows after disarming and the conversions on `tests/fixtures/decoder_flight.csv`, a cut of the
  first real bench log; the messages for a missing decoder, for a file without flights (the latter runs the real
  decoder) and for files that cannot be analysed; uploads into the user's folder (only the file name is kept, a
  different file with the same name is kept next to the first), decoding next to the log and deleting with it;
  geometry. `tests/test_events.py` also finds DISARM in that cut.
- `tests/test_users.py`: the demo accounts are created once with their flights, ASCII folder names, sign-up and
  sign-in, the sign-up messages, only a salted hash is stored, separate folders, deleting an account with its files,
  the admin cannot be deleted, password change and reset, the command-line tool.
- `tests/test_app.py` (Streamlit's `AppTest`): the welcome page comes first, a wrong password is refused, a user sees
  only their own flights, a new account starts empty, the admin opens and deletes flights and accounts, a deleted
  user is signed out, password change and reset, files that cannot be analysed show a message, an upload with an
  existing name does not replace the first file, a battery capacity of 0 is refused.
- Verified with the first bench log (20 October 2026, flight 8): all `COLUMN_MAP` headers, the
  flag names, and the mAh integration (103 mAh, the same as the decoder's `energyCumulative`). The 18 real flights
  of 6 and 16 November 2026 led to the rules of section 6. Still open: compare the "Used" value and the FC voltage
  once with the charger (current-sensor calibration).
