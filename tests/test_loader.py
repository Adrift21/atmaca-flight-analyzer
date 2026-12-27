"""Tests for loader.py and geo.py: a flight file becomes the normalized 10 Hz DataFrame."""
import json
from pathlib import Path

import pandas as pd
import pytest

import config
import geo
import loader
from tools.synthlog import COLUMNS

GUEST_FENCE = config.SAMPLES_DIR / "guest_fence.csv"
# A cut of the first real bench log (20 Oct 2026, flight 8, decoded with blackbox_decode 9.0.0): the first
# 30 s and the last 6 s of the flight, every 6th row (~20 Hz), 21 of the 128 columns. It starts with the row before
# the first GPS fix (lat = lon = 0) and ends 4 s after disarming.
DECODER_FIXTURE = Path(__file__).parent / "fixtures" / "decoder_flight.csv"
LAST_ARMED_S = 172.61     # last row with the ARM flag (the pilot disarmed here)
needs_decoder_fixture = pytest.mark.skipif(
    not DECODER_FIXTURE.exists(),
    reason="tests/fixtures/decoder_flight.csv (a cut of a real flight) is not in this copy of the project")


# ---------------------------------------------------------------- normalized CSV (samples)
def test_list_log_files_lists_only_flight_files_of_the_folder(tmp_path):
    names = [path.name for path in loader.list_log_files(config.SAMPLES_DIR)]
    assert "guest_fence.csv" in names
    assert "guest_fence.truth.json" not in names
    (tmp_path / "decoded" / "LOG").mkdir(parents=True)
    (tmp_path / "decoded" / "LOG" / "LOG.01.csv").write_text("x")
    (tmp_path / "LOG.TXT").write_text("x")
    assert loader.list_log_files(tmp_path) == [tmp_path / "LOG.TXT"]
    assert loader.list_log_files(tmp_path / "missing") == []


def test_normalized_columns_are_those_of_the_generator():
    assert config.NORMALIZED_COLUMNS == COLUMNS


def test_sample_loads_with_all_columns():
    df = loader.load_flight(GUEST_FENCE)
    for column in COLUMNS + ["x_m", "y_m", "dist_m"]:
        assert column in df.columns


def test_sample_has_ten_rows_per_second():
    df = loader.load_flight(GUEST_FENCE)
    duration_s = df["time_s"].iloc[-1] - df["time_s"].iloc[0]
    rows_per_second = (len(df) - 1) / duration_s
    assert abs(rows_per_second - config.SAMPLE_RATE_HZ) < 0.1


def test_missing_rth_reason_becomes_empty_text():
    df = loader.load_flight(GUEST_FENCE)
    assert df["rth_reason"].iloc[0] == ""


def test_distance_to_home_matches_the_truth():
    """Home is the first row; the farthest point is R plus the horizontal overshoot of the truth file."""
    df = loader.load_flight(GUEST_FENCE)
    truth = json.loads(GUEST_FENCE.with_suffix(".truth.json").read_text())
    farthest_m = truth["R_m"] + truth["fence_overshoot_h_m"]
    assert df["dist_m"].iloc[0] < 0.01
    assert abs(df["dist_m"].max() - farthest_m) < 0.05


def test_a_csv_file_is_one_flight():
    assert loader.flights_in_file(GUEST_FENCE) == [GUEST_FENCE]


# ---------------------------------------------------------------- INAV blackbox_decode CSV
def test_mode_from_flags():
    """Flag texts as they appear in the bench log."""
    assert loader.mode_from_flags("ARM|ANGLE|NAVPOSHOLD") == "EASY"
    assert loader.mode_from_flags("ARM|ANGLE|HEADINGHOLD|NAVRTH") == "RTH"     # the first matching rule wins
    assert loader.mode_from_flags("ARM|ANGLE|HEADINGHOLD") == "NORMAL"
    assert loader.mode_from_flags("ARM") == "SPORT"                            # no assisted mode: acro
    assert loader.mode_from_flags("ARM|FPVANGLEMIX") == "SPORT"                # a whole name, not a part of one


def test_is_armed_reads_the_arm_flag():
    assert loader.is_armed("ARM|ANGLE") == 1
    assert loader.is_armed("ANGLE") == 0
    assert loader.is_armed("ANGLE|PREARM") == 0                                # a whole name, not a part of one


@needs_decoder_fixture
def test_decoder_csv_is_resampled_to_10_hz():
    df = loader.load_flight(DECODER_FIXTURE)
    first_part = df[df["time_s"] <= 30]                                        # the cut has no gap here
    assert abs(len(first_part) - 30 * config.SAMPLE_RATE_HZ) <= 2
    assert first_part["time_s"].diff().max() < 0.15


@needs_decoder_fixture
def test_mah_matches_the_decoder_energy():
    """The integrated current equals the decoder's energyCumulative (mAh) column (rounded to whole mAh)."""
    df = loader.load_flight(DECODER_FIXTURE)
    raw = pd.read_csv(DECODER_FIXTURE, skipinitialspace=True)
    raw_time_s = (raw["time (us)"] - raw["time (us)"].iloc[0]) / 1_000_000
    fc_mah = raw[raw_time_s <= 30]["energyCumulative (mAh)"].iloc[-1]
    our_mah = df[df["time_s"] <= 30]["mah_drawn"].iloc[-1]
    assert abs(our_mah - fc_mah) <= 1


@needs_decoder_fixture
def test_rows_before_the_first_gps_fix_are_dropped():
    raw = pd.read_csv(DECODER_FIXTURE, skipinitialspace=True)
    assert raw["GPS_coord[0]"].iloc[0] == 0                                    # the log starts without a fix
    df = loader.load_flight(DECODER_FIXTURE)
    assert (df["lat"] != 0).all()
    assert df["dist_m"].max() < 10                                             # bench test: was ~5,200 km


@needs_decoder_fixture
def test_armed_comes_from_the_arm_flag():
    df = loader.load_flight(DECODER_FIXTURE)
    assert df["armed"].iloc[0] == 1
    assert df["armed"].iloc[-1] == 0                                           # the log goes on after disarming
    last_armed_s = df[df["armed"] == 1]["time_s"].iloc[-1]
    assert abs(last_armed_s - LAST_ARMED_S) < 0.15


@needs_decoder_fixture
def test_decoder_columns_are_converted():
    df = loader.load_flight(DECODER_FIXTURE)
    assert (df[df["time_s"] <= 30]["flight_mode"] == "SPORT").all()           # only the ARM flag
    assert (df[df["time_s"] <= 30]["failsafe"] == 0).all()                    # failsafePhase IDLE
    failsafe_part = df[df["time_s"].between(171, 176)]                        # RETURN_TO_HOME after an RC loss
    assert (failsafe_part["failsafe"] == 1).all()
    assert (failsafe_part["flight_mode"] == "RTH").all()                       # although the flag NAVRTH is missing
    assert df["failsafe"].iloc[-1] == 0                                        # IDLE again at the end
    assert df["flight_mode"].iloc[-1] == "NORMAL"
    assert (df["rc_link_ok"] == 1).all()
    assert (df["rth_reason"] == "").all()
    assert abs(df["alt_m"].iloc[0]) < 0.5                                      # metres above the take-off point
    assert abs(df["dist_m"].iloc[0] - 2.76) < 0.05                             # home = GPS_home of the log


@needs_decoder_fixture
def test_column_report_finds_every_column():
    for csv_path in [DECODER_FIXTURE, GUEST_FENCE]:
        for needed, column, found in loader.column_report(csv_path):
            assert found, (csv_path.name, column)


def test_missing_decoder_gives_a_clear_message(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DECODER_PATH", tmp_path / "bin" / "blackbox_decode.exe")
    log = tmp_path / "LOG00001.TXT"
    log.write_bytes(b"not a blackbox log")
    with pytest.raises(ValueError, match="decoder is missing"):
        loader.flights_in_file(log)


def test_a_file_without_flights_gives_a_clear_message(tmp_path, monkeypatch):
    if not config.DECODER_PATH.exists():
        pytest.skip("blackbox_decode.exe is not in tools/bin")
    log = tmp_path / "LOG00001.TXT"
    log.write_bytes(b"not a blackbox log")
    with pytest.raises(ValueError, match="found no flight"):
        loader.flights_in_file(log)


def test_save_upload_writes_into_the_users_folder(tmp_path):
    path = loader.save_upload(tmp_path / "kaan", "LOG00002.TXT", b"log bytes")
    assert path == tmp_path / "kaan" / "LOG00002.TXT"
    assert path.read_bytes() == b"log bytes"


def test_save_upload_keeps_only_the_file_name(tmp_path):
    path = loader.save_upload(tmp_path / "kaan", "../umut/LOG00002.TXT", b"log bytes")
    assert path == tmp_path / "kaan" / "LOG00002.TXT"
    assert not (tmp_path / "umut").exists()


def test_a_blackbox_log_is_decoded_next_to_it_and_deleted_with_it(tmp_path):
    log = tmp_path / "LOG00003.TXT"
    log.write_bytes(b"log bytes")
    assert loader.decoded_folder(log) == tmp_path / "decoded" / "LOG00003.TXT"
    assert loader.decoded_folder(log) != loader.decoded_folder(tmp_path / "LOG00003.BBL")
    loader.decoded_folder(log).mkdir(parents=True)
    (loader.decoded_folder(log) / "LOG00003.01.csv").write_text("x")
    loader.delete_log_file(log)
    assert not log.exists()
    assert not loader.decoded_folder(log).exists()


def test_save_upload_keeps_a_different_file_of_the_same_name(tmp_path):
    """Flight controllers reuse names such as LOG00001.TXT: a new log must not replace (or show) the old one."""
    first = loader.save_upload(tmp_path, "LOG00001.TXT", b"first flight day")
    again = loader.save_upload(tmp_path, "LOG00001.TXT", b"first flight day")
    second = loader.save_upload(tmp_path, "LOG00001.TXT", b"second flight day")
    third = loader.save_upload(tmp_path, "LOG00001.TXT", b"third flight day")
    assert first == again == tmp_path / "LOG00001.TXT"
    assert second == tmp_path / "LOG00001 (2).TXT"
    assert third == tmp_path / "LOG00001 (3).TXT"
    assert first.read_bytes() == b"first flight day"
    assert second.read_bytes() == b"second flight day"
    assert loader.save_upload(tmp_path, "LOG00001.TXT", b"second flight day") == second


def test_files_that_cannot_be_analysed_give_a_clear_message(tmp_path):
    """Uploads that are not flights must give a message for the page (ValueError), never another error."""
    sample = pd.read_csv(GUEST_FENCE)
    files = {
        "empty.csv": (b"", "empty or not a CSV"),
        "binary.csv": (bytes(range(256)) * 10, "empty or not a CSV"),
        "two_columns.csv": (b"time_s,lat\n0,41.17\n0.1,41.17\n", "columns missing in the normalized CSV"),
        "never_armed.csv": (sample.assign(armed=0).to_csv(index=False).encode(), "never armed"),
        "one_row.csv": (sample.head(1).to_csv(index=False).encode(), "only one row"),
    }
    for name, (data, message) in files.items():
        path = tmp_path / name
        path.write_bytes(data)
        with pytest.raises(ValueError, match=message):
            loader.load_flight(path)
    assert loader.column_report(tmp_path / "empty.csv") == []
    assert loader.column_report(tmp_path / "binary.csv") == []


# ---------------------------------------------------------------- geo.py
def test_to_xy_m_one_millidegree_north():
    x, y = geo.to_xy_m(41.001, 29.6, 41.0, 29.6)
    assert abs(x) < 1e-9
    assert abs(y - 111.32) < 0.01


def test_circle_points_are_at_the_radius():
    lats, lons = geo.circle_latlon(41.17, 29.6, 50.0)
    for lat, lon in zip(lats, lons):
        x, y = geo.to_xy_m(lat, lon, 41.17, 29.6)
        assert abs((x ** 2 + y ** 2) ** 0.5 - 50.0) < 0.01
