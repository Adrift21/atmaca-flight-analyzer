"""Tests for events.py: event times of the synthetic flights and the RTH reason inference."""
import json
from dataclasses import replace
from pathlib import Path

import pytest

import config
import events
import loader
from models import Params

# The safety parameters the synthetic samples were made with (see their *.truth.json); independent of the
# sidebar defaults in config.py, so changing a default does not change the expected values.
SAMPLE_PARAMS = Params(fence_radius_m=50.0, fence_height_m=30.0, release_margin_m=15.0, confirm_s=1.0,
                       capacity_mah=3000.0, reserve=0.20, landing_allowance_mah=150.0,
                       return_cost_mah_per_m=0.9, warning_s=5.0)
TOLERANCE_S = 0.15        # the samples log the last row before a change; the detector finds the first row after it

# Cuts of real flights, same 21 columns as decoder_flight.csv (decoded with blackbox-tools main, cf74006):
#   failsafe_flicker.csv  6 Nov 2026, flight 9, 69–79 s, every 3rd row: the link flickers, then a failsafe RTH
#   pilot_rth_crash.csv   6 Nov 2026, flight 9, 270 s – end, every 6th row: pilot RTH ~190 m out in NORMAL, crash
#   rth_cancelled.csv     16 Nov 2026, flight 9, whole flight, every 6th row: pilot RTH cancelled after 8 s
#   sf_landing.csv        6 Nov 2026, flight 2, 150–200 s, every 6th row: SF landing button pressed twice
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


def events_of_fixture(name: str) -> list:
    """Return the events of one cut of a real flight."""
    return events.find_events(loader.load_flight(real_flight(FIXTURES_DIR / f"{name}.csv")), REAL_PARAMS)


def first_of(found: list, kind: str):
    """Return the first event of this kind."""
    for event in found:
        if event.kind == kind:
            return event
    raise KeyError(kind)


def test_guest_fence_event_times():
    df, truth = load_sample("guest_fence")
    found = events.find_events(df, SAMPLE_PARAMS)
    breach = first_of(found, "FENCE_BREACH")
    rth = first_of(found, "RTH_START")
    assert abs(breach.time_s - (truth["breach_first_exceed_s"] + truth["confirm_s"])) < TOLERANCE_S
    assert rth.detail == "FENCE"
    assert abs(rth.time_s - truth["rth_start_s"]) < TOLERANCE_S
    assert abs(first_of(found, "FENCE_RELEASE").time_s - truth["release_s"]) < TOLERANCE_S
    assert found[0].kind == "ARM"
    assert found[-1].kind == "DISARM"


def test_failsafe_event_times():
    df, truth = load_sample("failsafe_rth")
    found = events.find_events(df, SAMPLE_PARAMS)
    rth = first_of(found, "RTH_START")
    assert abs(first_of(found, "LINK_LOST").time_s - truth["link_lost_s"]) < TOLERANCE_S
    assert rth.detail == "FAILSAFE"
    assert abs(rth.time_s - truth["rth_start_s"]) < TOLERANCE_S
    assert abs(first_of(found, "LINK_RESTORED").time_s - truth["link_restored_s"]) < TOLERANCE_S


def test_events_are_sorted_by_time():
    df, _ = load_sample("failsafe_rth")
    times = [event.time_s for event in events.find_events(df, SAMPLE_PARAMS)]
    assert times == sorted(times)


def test_rth_reason_is_inferred_when_the_log_has_none():
    """battery_rth flies in NORMAL, where the drone has no battery RTH, so only the pilot can have started it."""
    expected = {"guest_fence": "FENCE", "failsafe_rth": "FAILSAFE", "battery_rth": "PILOT"}
    for name, reason in expected.items():
        df, _ = load_sample(name)
        df["rth_reason"] = ""
        rth = first_of(events.find_events(df, SAMPLE_PARAMS), "RTH_START")
        assert rth.detail == f"{reason} (inferred)", name


def test_battery_reason_is_inferred_in_easy():
    df, _ = load_sample("battery_rth")
    df["rth_reason"] = ""
    df["flight_mode"] = df["flight_mode"].replace("NORMAL", "EASY")
    rth = first_of(events.find_events(df, SAMPLE_PARAMS), "RTH_START")
    assert rth.detail == "BATTERY (inferred)"


def test_rth_reason_rules():
    """The rules of infer_rth_reason on hand-written rows; T(60 m) = 2250 − 0.9 · 60 = 2196 mAh."""
    easy, normal = {"flight_mode": "EASY"}, {"flight_mode": "NORMAL"}
    empty_battery = {"failsafe": 0, "dist_m": 60.0, "mah_drawn": 2190.0}
    outside_fence = {"failsafe": 0, "dist_m": 60.0, "mah_drawn": 500.0}
    assert events.infer_rth_reason(easy, empty_battery, SAMPLE_PARAMS) == "BATTERY"
    assert events.infer_rth_reason(easy, outside_fence, SAMPLE_PARAMS) == "FENCE"
    assert events.infer_rth_reason(normal, empty_battery, SAMPLE_PARAMS) == "PILOT"
    assert events.infer_rth_reason(normal, outside_fence, SAMPLE_PARAMS) == "PILOT"


def test_leaving_easy_restarts_the_breach_count():
    """guest_fence is beyond R from 17.8 s; 0.3 s in another mode move the breach from 18.8 s to 19.3 s."""
    for mode in ["NORMAL", "SPORT", "LAND"]:
        df, _ = load_sample("guest_fence")
        df.loc[df["time_s"].between(17.95, 18.25), "flight_mode"] = mode
        breach = first_of(events.find_events(df, SAMPLE_PARAMS), "FENCE_BREACH")
        assert abs(breach.time_s - 19.3) < TOLERANCE_S, mode


def test_sf_landing_button_is_shown_as_land():
    modes = [event for event in events_of_fixture("sf_landing") if event.kind == "MODE"]
    land_times = [event.time_s for event in modes if event.detail == "LAND"]
    easy_times = [event.time_s for event in modes if event.detail == "EASY"]
    assert len(land_times) == 2
    assert abs(land_times[0] - 7.3) < TOLERANCE_S
    assert abs(easy_times[0] - 15.1) < TOLERANCE_S
    assert abs(land_times[1] - 42.4) < TOLERANCE_S


def test_failsafe_rth_of_a_real_log():
    rth = first_of(events_of_fixture("failsafe_flicker"), "RTH_START")
    assert rth.detail == "FAILSAFE (inferred)"
    assert abs(rth.time_s - 6.4) < TOLERANCE_S


def test_pilot_rth_outside_the_fence_in_normal():
    """The fence works only in EASY: no breach, and the RTH is the pilot's."""
    found = events_of_fixture("pilot_rth_crash")
    rths = [event for event in found if event.kind == "RTH_START"]
    assert [rth.detail for rth in rths] == ["PILOT (inferred)", "PILOT (inferred)"]
    assert abs(rths[0].time_s - 8.1) < TOLERANCE_S
    assert abs(rths[1].time_s - 9.7) < TOLERANCE_S
    kinds = [event.kind for event in found]
    assert "FENCE_BREACH" not in kinds
    assert "ALTITUDE_BREACH" not in kinds


def test_cancelled_pilot_rth():
    found = events_of_fixture("rth_cancelled")
    rth = first_of(found, "RTH_START")
    assert rth.detail == "PILOT (inferred)"
    assert abs(rth.time_s - 16.2) < TOLERANCE_S
    modes = [event for event in found if event.kind == "MODE"]
    assert [event.detail for event in modes] == ["RTH", "NORMAL"]
    assert abs(modes[1].time_s - 24.2) < TOLERANCE_S


def test_altitude_breach_only_above_h():
    df, _ = load_sample("guest_fence")                       # flies at 8 m
    default_kinds = [event.kind for event in events.find_events(df, SAMPLE_PARAMS)]
    assert "ALTITUDE_BREACH" not in default_kinds
    low_fence = replace(SAMPLE_PARAMS, fence_height_m=5.0)
    low_fence_kinds = [event.kind for event in events.find_events(df, low_fence)]
    assert "ALTITUDE_BREACH" in low_fence_kinds


def test_disarm_of_a_real_log():
    """The bench-log cut goes on after disarming, so DISARM is found once, at the last row with the ARM flag."""
    disarms = [event for event in events_of_fixture("decoder_flight") if event.kind == "DISARM"]
    assert len(disarms) == 1
    assert abs(disarms[0].time_s - 172.61) < 0.15
