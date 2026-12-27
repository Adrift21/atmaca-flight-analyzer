"""Reads a flight file into the normalized DataFrame (one row every 0.1 s, one flight).

Normalized CSV files (the samples) are read directly; INAV blackbox logs (.TXT/.BBL) are decoded once with
blackbox_decode and converted.
"""
import shutil
import subprocess
from pathlib import Path

import pandas as pd

import config
import geo


def list_log_files(folder: Path) -> list[Path]:
    """Return the flight files in one user's folder (its decoded/ sub-folder is skipped)."""
    if not folder.exists():
        return []
    return [path for path in sorted(folder.iterdir())
            if path.is_file() and path.suffix.lower() in config.LOG_EXTENSIONS]


def save_upload(folder: Path, name: str, data: bytes) -> Path:
    """Write an uploaded file into the user's folder and return its path.

    The same file again is not written twice. A different file with the name of an existing one does not replace
    it (flight controllers reuse names such as LOG00001.TXT): it is saved as "LOG00001 (2).TXT".
    """
    name = Path(name).name                       # the file name only, so nothing is written outside the folder
    path = folder / name
    number = 1
    while path.exists() and path.read_bytes() != data:
        number += 1
        path = folder / f"{Path(name).stem} ({number}){Path(name).suffix}"
    if not path.exists():
        folder.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return path


def delete_log_file(path: Path) -> None:
    """Delete a flight file and the decoder output made from it."""
    if decoded_folder(path).exists():
        shutil.rmtree(decoded_folder(path))
    path.unlink()


def decoded_folder(path: Path) -> Path:
    """Where the flights of a blackbox log are decoded to: decoded/<log file name>/ next to the log.

    The whole file name, so LOG00001.TXT and LOG00001.BBL do not share their flights.
    """
    return path.parent / config.DECODED_FOLDER / path.name


def flights_in_file(path: Path) -> list[Path]:
    """One CSV per flight: a normalized CSV is one flight; a blackbox log is decoded once into decoded/<log>/."""
    if path.suffix.lower() == ".csv":
        return [path]
    out_dir = decoded_folder(path)
    if len(list(out_dir.glob("*.csv"))) == 0:
        decode_blackbox(path, out_dir)
    return sorted(out_dir.glob("*.csv"))


def decode_blackbox(path: Path, out_dir: Path) -> None:
    """Run blackbox_decode on a copy of the log in out_dir (the decoder writes its CSV files next to its input)."""
    if not config.DECODER_PATH.exists():
        raise ValueError(f"The blackbox decoder is missing. Download blackbox-tools-9.0.0_windows-x86_64.zip from "
                         f"{config.DECODER_URL} and copy bin/blackbox_decode.exe to {config.DECODER_PATH}.")
    out_dir.mkdir(parents=True, exist_ok=True)
    log_copy = out_dir / path.name
    shutil.copyfile(path, log_copy)
    command = [str(config.DECODER_PATH)] + config.DECODER_ARGS + [str(log_copy)]
    result = subprocess.run(command, capture_output=True, text=True)
    log_copy.unlink()                            # keep only the decoder output
    if len(list(out_dir.glob("*.csv"))) == 0:    # the decoder exits with 0 even when it finds no flight
        message = result.stderr.strip().replace(str(log_copy), path.name)    # no folder names of this computer
        raise ValueError(f"blackbox_decode found no flight in {path.name}: {message}")


def load_flight(csv_path: Path) -> pd.DataFrame:
    """Read a normalized or decoder CSV and return the normalized DataFrame with x_m, y_m and dist_m.

    Raise ValueError with a message for the page when the file cannot be analysed.
    """
    df = read_csv(csv_path, dtype={"rth_reason": str})
    if "time_s" not in df.columns:               # not a normalized CSV, so a blackbox_decode CSV
        df = normalize_decoder_csv(df)
    missing = [column for column in config.NORMALIZED_COLUMNS if column not in df.columns]
    if len(missing) > 0:
        raise ValueError(f"columns missing in the normalized CSV: {', '.join(missing)} (see the Data section)")
    df = drop_rows_before_gps_fix(df)
    if df["armed"].sum() == 0:
        raise ValueError("The motors were never armed in this flight (after the first GPS fix): nothing to analyse.")
    if len(df) < 2:
        raise ValueError("The flight has only one row with a GPS fix: nothing to analyse.")
    df["rth_reason"] = df["rth_reason"].fillna("")
    home_lat, home_lon = find_home(df)
    df["home_lat"] = home_lat                    # kept in every row, so a part of the flight still knows home
    df["home_lon"] = home_lon
    x, y = geo.to_xy_m(df["lat"], df["lon"], home_lat, home_lon)
    df["x_m"] = x
    df["y_m"] = y
    df["dist_m"] = (x ** 2 + y ** 2) ** 0.5
    return df


def read_csv(csv_path: Path, **options) -> pd.DataFrame:
    """pandas.read_csv, with a ValueError for the page when the file is empty or not CSV text."""
    try:
        return pd.read_csv(csv_path, skipinitialspace=True, **options)
    except (UnicodeDecodeError, pd.errors.EmptyDataError, pd.errors.ParserError):
        raise ValueError("The file is empty or not a CSV text file.") from None


def find_home(df: pd.DataFrame) -> tuple[float, float]:
    """Return (lat, lon) of home: GPS_home of the log if it has one, otherwise the first row with a GPS fix."""
    lat_column, lon_column = "lat", "lon"
    if "home_lat" in df.columns:                 # GPS_home of a blackbox log, or set by load_flight()
        lat_column, lon_column = "home_lat", "home_lon"
    row = df.iloc[first_fix_number(df[lat_column], df[lon_column])]
    return float(row[lat_column]), float(row[lon_column])


def drop_rows_before_gps_fix(df: pd.DataFrame) -> pd.DataFrame:
    """Remove the rows before the first valid GPS position (INAV logs lat = lon = 0 until the first fix)."""
    return df.iloc[first_fix_number(df["lat"], df["lon"]):].reset_index(drop=True)


def first_fix_number(lats: pd.Series, lons: pd.Series) -> int:
    """Number of the first row whose position is present and not 0 (INAV writes 0 before the first fix)."""
    for number, (lat, lon) in enumerate(zip(lats, lons)):
        if pd.notna(lat) and pd.notna(lon) and lat != 0 and lon != 0:
            return number
    raise ValueError("The flight has no row with a valid GPS fix.")


def nearest_row(df: pd.DataFrame, time_s: float) -> pd.Series:
    """The row of the flight nearest to this time."""
    time_gap_s = (df["time_s"] - time_s).abs()
    return df.loc[time_gap_s.idxmin()]


# ---------------------------------------------------------------- INAV blackbox_decode CSV
def normalize_decoder_csv(raw: pd.DataFrame) -> pd.DataFrame:
    """Convert a blackbox_decode CSV into the normalized 10 Hz columns (docs/ANALYSIS_RULES.md, section 3.2)."""
    new_names = {}
    missing = []
    for name, header in config.COLUMN_MAP.items():
        new_names[header] = name
        if header not in raw.columns and name not in config.OPTIONAL_COLUMNS:
            missing.append(header)
    if len(missing) > 0:
        raise ValueError(f"columns missing in the decoder CSV: {', '.join(missing)} (see the Data section)")
    used_headers = [header for header in new_names if header in raw.columns]
    raw = raw[used_headers].rename(columns=new_names)       # only the columns the analyzer uses
    raw = raw.ffill()                            # empty GPS cells get the last value: GPS is slower than the FC
    raw["time_s"] = (raw["time_us"] - raw["time_us"].iloc[0]) / 1_000_000          # µs -> s since arming
    dt_s = raw["time_s"].diff().fillna(0)                                         # time since the previous row
    raw["mah_drawn"] = (raw["current_a"] * dt_s / 3.6).cumsum()   # A·s / 3.6 = mAh, as in tools/synthlog.py
    bins = (raw["time_s"] * config.SAMPLE_RATE_HZ).astype(int)    # number of the 0.1 s bin of every row
    rows = raw[~bins.duplicated()].reset_index(drop=True)          # keep the first row of every bin
    return normalized_columns(rows)


def normalized_columns(rows: pd.DataFrame) -> pd.DataFrame:
    """Build the normalized columns from the renamed decoder columns."""
    wanted = config.NORMALIZED_COLUMNS + ["home_lat", "home_lon"]
    df = rows[[name for name in wanted if name in rows.columns]].copy()    # these need no conversion
    df["armed"] = [is_armed(str(flags)) for flags in rows["mode_flags"]]   # the log goes on after disarming
    altitude_cm = rows["nav_alt_cm"] if "nav_alt_cm" in rows.columns else rows["baro_alt_cm"]
    df["alt_m"] = (altitude_cm - altitude_cm.iloc[0]) / 100      # cm -> m above the take-off point
    df["flight_mode"] = [mode_from_flags(str(flags)) for flags in rows["mode_flags"]]
    df.loc[rows["failsafe_phase"] == config.FAILSAFE_RTH, "flight_mode"] = "RTH"   # INAV sets no NAVRTH flag then
    sf_throttle = (rows["throttle_us"] - config.SF_LAND_THROTTLE_US).abs() <= config.SF_LAND_TOLERANCE_US
    df.loc[(df["flight_mode"] == "EASY") & sf_throttle, "flight_mode"] = "LAND"    # SF landing button pressed
    df["rth_reason"] = ""                        # not in the log; events.py infers it
    df["failsafe"] = (rows["failsafe_phase"] != config.FAILSAFE_IDLE).astype(int)
    df["rc_link_ok"] = rows["rx_signal"]
    df["sticks_centered"] = sticks_centered(rows)
    return df


def mode_from_flags(flags: str) -> str:
    """ATMACA mode from the flightModeFlags text ("ARM|ANGLE"): the first matching rule of config.MODE_RULES."""
    for mode, flag in config.MODE_RULES:
        if flag in flags.split("|"):             # whole names only: "FPVANGLEMIX" is not "ANGLE"
            return mode
    return "SPORT"                               # no assisted mode active: acro


def is_armed(flags: str) -> int:
    """1 when config.ARMED_FLAG is one of the names in the flightModeFlags text ("ARM|ANGLE"), else 0."""
    return int(config.ARMED_FLAG in flags.split("|"))    # whole names only: "PREARM" is not "ARM"


def sticks_centered(rows: pd.DataFrame) -> pd.Series:
    """1 when roll, pitch and yaw are in their centre band and the throttle is in its (wider) band."""
    roll_ok = (rows["roll_us"] - config.STICK_CENTER_US).abs() <= config.STICK_DEADBAND_US
    pitch_ok = (rows["pitch_us"] - config.STICK_CENTER_US).abs() <= config.STICK_DEADBAND_US
    yaw_ok = (rows["yaw_us"] - config.STICK_CENTER_US).abs() <= config.STICK_DEADBAND_US
    throttle_ok = (rows["throttle_us"] - config.STICK_CENTER_US).abs() <= config.THROTTLE_DEADBAND_US
    return (roll_ok & pitch_ok & yaw_ok & throttle_ok).astype(int)


def column_report(csv_path: Path) -> list[tuple[str, str, bool]]:
    """For the "Data" section: (needed column, column header in the file, found?) for every expected column.

    Empty for a file that is not CSV text (it has no columns to report).
    """
    try:
        header = read_csv(csv_path, nrows=0).columns
    except ValueError:
        return []
    report = []
    if "time_s" in header:                       # normalized CSV
        for column in config.NORMALIZED_COLUMNS:
            report.append((column, column, column in header))
    else:                                        # blackbox_decode CSV
        for name, column in config.COLUMN_MAP.items():
            report.append((name, column, column in header))
    return report
