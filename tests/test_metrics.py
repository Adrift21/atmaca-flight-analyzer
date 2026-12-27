"""Tests for metrics.py: the values must reproduce the ground truth in samples/*.truth.json."""
import json
from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest

import config
import events
import loader
import metrics
from models import Params


# The safety parameters the synthetic samples were made with (see their *.truth.json); independent of the
# sidebar defaults in config.py, so changing a default does not change the expected values.
SAMPLE_PARAMS = Params(fence_radius_m=50.0, fence_height_m=30.0, release_margin_m=15.0, confirm_s=1.0,
                       capacity_mah=3000.0, reserve=0.20, landing_allowance_mah=150.0,
                       return_cost_mah_per_m=0.9, warning_s=5.0)

# Cuts of real flights (decoded with blackbox-tools main, cf74006; sources also in test_events.py):
#   failsafe_flicker.csv  6 Nov 2026, flight 9, 69–79 s, every 3rd row: 8 link losses in 5 s, then a failsafe RTH
#   pilot_rth_crash.csv   6 Nov 2026, flight 9, 270 s – end, every 6th row: pilot RTH ~190 m out in NORMAL, crash
#   rth_landing.csv       15 Nov 2026, flight 4, whole flight, every 6th row: pilot RTH lands 6.3 m from home
#   rth_cancelled.csv     16 Nov 2026, flight 9, whole flight, every 6th row: pilot RTH cancelled after 8 s
FIXTURES_DIR = Path(__file__).parent / "fixtures"
REAL_PARAMS = replace(SAMPLE_PARAMS, fence_height_m=80.0)          # H = 80 m on the real drone


def real_flight(path: Path) -> Path:
    """The path of a cut of a real flight; the test is skipped when tests/fixtures/ is not in this copy."""
    if not path.exists():
        pytest.skip(f"tests/fixtures/{path.name} (a cut of a real flight) is not in this copy of the project")
    return path


def load_sample(name: str):
    """Return (DataFrame, truth dictionary) of one synthetic sample."""
    csv_path = config.SAMPLES_DIR / f"{name}.csv"
    truth = json.loads(csv_path.with_suffix(".truth.json").read_text())
    return loader.load_flight(csv_path), truth


def analyse(name: str):
    """Return (metric rows, events, truth) of one sample analysed with the default parameters."""
    df, truth = load_sample(name)
    found = events.find_events(df, SAMPLE_PARAMS)
    return metrics.compute_metrics(df, found, SAMPLE_PARAMS), found, truth


def analyse_fixture(name: str):
    """Return the metric rows of one cut of a real flight."""
    df = loader.load_flight(real_flight(FIXTURES_DIR / f"{name}.csv"))
    return metrics.compute_metrics(df, events.find_events(df, REAL_PARAMS), REAL_PARAMS)


def row_named(rows, name: str):
    """Return the metric row with this name."""
    for row in rows:
        if row.name == name:
            return row
    raise KeyError(name)


def test_battery_threshold_formula():
    """T(d) = C·(1 − r) − L − k·d; with the defaults 3000 · 0.8 − 150 − 0.9 · d."""
    assert abs(metrics.battery_threshold(SAMPLE_PARAMS, 0.0) - 2250.0) < 1e-6
    assert abs(metrics.battery_threshold(SAMPLE_PARAMS, 100.0) - 2160.0) < 1e-6


def test_summary_used_charge_matches_the_truth():
    df, truth = load_sample("battery_rth")
    used = row_named(metrics.summary(df, SAMPLE_PARAMS), "Used")
    assert abs(used.value - (truth["C_mAh"] - truth["remaining_mah"])) <= 1


def test_hover_drift_matches_the_truth():
    for name in ["hover_before_tuning", "hover_after_tuning", "hover_windy_day", "hover_calm_day"]:
        df, _ = load_sample(name)
        assert len(metrics.hover_segments(df)) == 1, name
        rows, _, truth = analyse(name)
        assert abs(row_named(rows, "Hover drift RMS").value - truth["hover_drift_rms_m"]) < 0.05, name
        assert abs(row_named(rows, "Hover drift max").value - truth["hover_drift_max_m"]) < 0.05, name
        assert abs(row_named(rows, "Hover altitude RMS").value - truth["alt_hold_rms_m"]) < 0.05, name


def test_hover_before_tuning_fails_and_after_tuning_passes():
    before, _, _ = analyse("hover_before_tuning")
    after, _, _ = analyse("hover_after_tuning")
    assert row_named(before, "Hover drift RMS").passed is False
    assert row_named(after, "Hover drift RMS").passed is True


def test_fence_matches_the_truth():
    for name in ["guest_fence", "guest_fence_slow_response"]:
        rows, _, truth = analyse(name)
        assert abs(row_named(rows, "Fence response").value - truth["fence_response_s"]) < 0.15, name
        assert abs(row_named(rows, "Fence release at").value - truth["release_s"]) < 0.15, name
        assert abs(row_named(rows, "Fence overshoot horizontal").value - truth["fence_overshoot_h_m"]) < 0.15, name
        assert abs(row_named(rows, "Fence overshoot vertical").value - truth["fence_overshoot_v_m"]) < 0.15, name


def test_slow_fence_response_fails():
    rows, _, _ = analyse("guest_fence_slow_response")                  # 1.3 s after the confirmed breach
    assert row_named(rows, "Fence response").passed is False


def test_fence_rth_that_starts_at_once_passes():
    """The breach of guest_fence is confirmed at 18.8 s; an RTH at that moment (0.0 s) or 0.1 s later must count."""
    for response_s in [0.0, 0.1]:
        df, _ = load_sample("guest_fence")
        early = df["time_s"].between(18.8 + response_s - 0.01, 19.55)       # the sample itself starts its RTH at 19.6 s
        df.loc[early, "flight_mode"] = "RTH"
        df.loc[early, "rth_reason"] = "FENCE"
        found = events.find_events(df, SAMPLE_PARAMS)
        assert metrics.first_event(found, "FENCE_BREACH") is not None, response_s
        response = row_named(metrics.compute_metrics(df, found, SAMPLE_PARAMS), "Fence response")
        assert abs(response.value - response_s) < 0.01
        assert response.passed is True


def test_breach_without_fence_rth_fails():
    """failsafe_rth flies 259 m out and never starts a fence RTH; in EASY (R = 50 m) that is a failed fence."""
    df, _ = load_sample("failsafe_rth")
    df["flight_mode"] = df["flight_mode"].replace("NORMAL", "EASY")
    rows = metrics.compute_metrics(df, events.find_events(df, SAMPLE_PARAMS), SAMPLE_PARAMS)
    response = row_named(rows, "Fence response (no fence RTH)")
    assert response.value is None
    assert response.passed is False


def test_fence_is_not_tested_in_normal():
    """Far outside R, but flown in NORMAL: all four SC-6 rows are N/A."""
    fence_rows = [row for row in analyse_fixture("pilot_rth_crash") if row.criterion == "SC-6"]
    assert len(fence_rows) == 4
    for row in fence_rows:
        assert row.value is None, row.name
        assert row.passed is None, row.name


def test_failsafe_response_counts_from_the_last_link_loss():
    """The link is lost 8 times; counted from the first loss the response would be 4.9 s (FAIL)."""
    rows = analyse_fixture("failsafe_flicker")
    response = row_named(rows, "Failsafe response")
    assert abs(response.value - 0.62) < 0.15
    assert response.passed is True
    assert abs(row_named(rows, "Link restored at").value - 6.7) < 0.15
    assert abs(row_named(rows, "Control regained at").value - 7.7) < 0.15


def test_battery_rth_matches_the_truth():
    for name in ["battery_rth", "battery_rth_west"]:
        rows, found, truth = analyse(name)
        rth = metrics.first_event(found, "RTH_START", "BATTERY")
        assert abs(rth.time_s - truth["rth_start_s"]) < 0.15, name
        assert abs(row_named(rows, "Battery threshold error").value - truth["battery_threshold_error_mah"]) < 3, name
        assert abs(row_named(rows, "Remaining after battery RTH").value - truth["remaining_mah"]) < 3, name
        assert abs(row_named(rows, "RTH landing error").value - truth["landing_error_m"]) < 0.15, name
        assert abs(row_named(rows, "Return cost k (measured)").value - truth["k_estimate_mAh_per_m"]) < 0.02, name


def test_rth_that_landed_gives_landing_error_and_return_cost():
    rows = analyse_fixture("rth_landing")
    landing = row_named(rows, "RTH landing error")
    assert abs(landing.value - 6.3) < 0.15
    assert landing.passed is False
    assert abs(row_named(rows, "Return cost k (measured)").value - 0.86) < 0.05


def test_rth_that_did_not_land_is_not_measured():
    """A crash at ~20 m/s and a cancelled RTH: neither SC-3 nor k."""
    for name in ["pilot_rth_crash", "rth_cancelled"]:
        rows = analyse_fixture(name)
        assert row_named(rows, "RTH landing error").value is None, name
        assert row_named(rows, "Return cost k (measured)").value is None, name


def endurance_rows(modes: list[str], armed: list[int] | None = None) -> list:
    """Return the SC-8 rows of a hand-written 601 s flight with these modes, evenly spread (armed unless given)."""
    step_s = 601 / (len(modes) - 1)
    times = [number * step_s for number in range(len(modes))]
    if armed is None:
        armed = [1] * len(modes)
    df = pd.DataFrame({"time_s": times, "flight_mode": modes, "armed": armed, "mah_drawn": [2000.0] * len(modes)})
    return metrics.endurance(df, SAMPLE_PARAMS)


def test_endurance_counts_manual_time_after_the_first_easy_row():
    arming_in_normal = endurance_rows(["NORMAL", "NORMAL", "EASY", "RTH", "LAND"])
    assert [row.passed for row in arming_in_normal] == [True, True]
    for manual_mode in ["NORMAL", "SPORT"]:
        manual_later = endurance_rows(["NORMAL", "EASY", manual_mode, "EASY", "LAND"])
        assert manual_later[0].passed is False, manual_mode
    without_easy = endurance_rows(["NORMAL", "NORMAL", "RTH", "LAND"])
    assert [row.value for row in without_easy] == [None, None]


def test_endurance_ignores_the_rows_after_disarming():
    """The log goes on for 0.2–0.3 s after disarming, usually in NORMAL; that is not flying."""
    rows = endurance_rows(["NORMAL", "EASY", "EASY", "LAND", "NORMAL"], armed=[1, 1, 1, 1, 0])
    assert rows[0].value == 0
    assert rows[0].passed is True


def test_summary_shows_the_start_voltage():
    df, _ = load_sample("guest_fence")                                       # starts at 23.89 V (6S)
    assert row_named(metrics.summary(df, SAMPLE_PARAMS), "Start voltage").value == 23.9


def test_return_cost_comes_from_the_rth_that_landed():
    """A 3 s RTH at 30 s that the pilot cancels must not change k of the battery RTH that lands (0.9 mAh/m)."""
    df, truth = load_sample("battery_rth")
    df.loc[df["time_s"].between(30, 33), "flight_mode"] = "RTH"
    rows = metrics.compute_metrics(df, events.find_events(df, SAMPLE_PARAMS), SAMPLE_PARAMS)
    assert abs(row_named(rows, "Return cost k (measured)").value - truth["k_estimate_mAh_per_m"]) < 0.02


def test_failsafe_matches_the_truth():
    for name in ["failsafe_rth", "failsafe_rth_long_range"]:
        rows, _, truth = analyse(name)
        assert abs(row_named(rows, "Failsafe response").value - truth["failsafe_response_s"]) < 0.15, name
        assert abs(row_named(rows, "Link restored at").value - truth["link_restored_s"]) < 0.15, name
        assert abs(row_named(rows, "Control regained at").value - truth["control_regained_s"]) < 0.25, name


def test_criteria_not_tested_are_not_applicable():
    hover_rows, _, _ = analyse("hover_before_tuning")
    for name in ["Fence response", "Fence overshoot horizontal", "Fence overshoot vertical"]:
        assert row_named(hover_rows, name).value is None
        assert row_named(hover_rows, name).passed is None
    fence_rows, _, _ = analyse("guest_fence")
    assert row_named(fence_rows, "RTH landing error").value is None
    assert row_named(fence_rows, "Hover drift RMS").value is None
    assert row_named(fence_rows, "Time in NORMAL or SPORT").value is None       # flight shorter than 10 min


def test_touchdown_is_the_last_armed_row():
    """battery_rth lands 2.0 m from the take-off point (the truth's landing error)."""
    df, truth = load_sample("battery_rth")
    touchdown = metrics.last_armed_row(df)
    assert touchdown["armed"] == 1
    assert abs(touchdown["dist_m"] - truth["landing_error_m"]) < 0.15
