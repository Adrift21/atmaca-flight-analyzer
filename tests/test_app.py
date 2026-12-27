"""Tests for app.py, run with Streamlit's AppTest: the welcome page, private flights and the admin panel."""
import pytest
from streamlit.testing.v1 import AppTest

import config
import loader
import users

APP_TIMEOUT_S = 120                      # one run draws a whole flight (map and six charts)


@pytest.fixture(autouse=True)
def empty_data_dir(tmp_path, monkeypatch):
    """Every test starts with only the demo accounts, in its own data folder."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "USERS_DB", tmp_path / "data" / "users.db")
    monkeypatch.setattr(config, "SCRYPT_COST", (2 ** 4, 8, 1))         # fast; the cost is stored in every hash


def open_page() -> AppTest:
    """A new browser tab on the page."""
    page = AppTest.from_file("../app.py", default_timeout=APP_TIMEOUT_S)
    return page.run()


def sign_in(page: AppTest, name: str, password: str) -> AppTest:
    """Fill in the sign-in form and send it."""
    page.text_input[0].input(name)
    page.text_input[1].input(password)
    page.button(key="FormSubmitter:sign_in-Sign in").click()
    return page.run()


def button_labelled(page: AppTest, label: str):
    """The first button with this label."""
    return next(button for button in page.button if button.label == label)


def test_the_welcome_page_comes_first():
    page = open_page()
    assert not page.exception
    assert [tab.label for tab in page.tabs] == ["Sign in", "Create an account"]
    assert page.caption[-1].value.startswith("Forgot your password?")
    assert len(page.sidebar.children) == 0                              # nothing of the analyzer yet


def test_a_wrong_password_is_refused():
    page = sign_in(open_page(), "Kaan Emre Evci", "wrong-pass")
    assert [error.value for error in page.error] == ["Wrong user name or password."]
    assert len(page.sidebar.children) == 0


def test_a_user_sees_only_their_own_flights():
    page = sign_in(open_page(), "Umut Can Ünlü", "Umut.2026")
    assert not page.exception
    umut = users.find_user("Umut Can Ünlü")
    assert page.sidebar.selectbox(key="log_file").options == [
        path.name for path in loader.list_log_files(users.folder_of(umut))]
    assert len(page.sidebar.radio) == 0                                 # no admin panel


def test_a_new_account_starts_empty():
    page = open_page()
    page.text_input(key="sign_up_name").input("Ece Nur")
    page.text_input(key="sign_up_password").input("secret-pass")
    page.text_input(key="sign_up_password_again").input("secret-pass")
    page.button(key="FormSubmitter:sign_up-Create account").click()
    page.run()
    assert not page.exception
    assert "no flights yet" in page.info[0].value
    assert users.find_user("Ece Nur").role == config.USER_ROLE


def test_the_admin_opens_a_flight_of_any_user():
    page = sign_in(open_page(), "admin", "Admin.2026")
    assert page.title[0].value == "Admin panel"
    assert [(metric.label, metric.value) for metric in page.metric] == [("Users", "3"), ("Flight files", "10")]
    button_labelled(page, "Open").click()
    page.run()
    assert not page.exception
    assert page.sidebar.radio[0].value == "Flight analysis"
    assert page.title[0].value.startswith("Kaan Emre Evci – ")


def test_the_admin_deletes_a_flight_file_and_an_account():
    page = sign_in(open_page(), "admin", "Admin.2026")
    kaan = users.find_user("Kaan Emre Evci")
    first_file = loader.list_log_files(users.folder_of(kaan))[0]
    button_labelled(page, "Delete").click()
    page.run()
    button_labelled(page, "Delete the file").click()
    page.run()
    assert not first_file.exists()
    button_labelled(page, "Delete the account of Kaan Emre Evci").click()
    page.run()
    button_labelled(page, "Delete the account").click()
    page.run()
    assert not page.exception
    assert users.find_user("Kaan Emre Evci") is None
    assert page.metric[0].value == "2"


def test_a_deleted_user_is_signed_out():
    page = sign_in(open_page(), "Ali Yağmur Demirel", "Ali.2026")
    users.delete_user(users.find_user("Ali Yağmur Demirel"))           # by the admin, in another tab
    page.run()
    assert len(page.sidebar.children) == 0
    assert page.warning[0].value == "Your account has been deleted."


def test_a_user_changes_their_password_in_the_sidebar():
    page = sign_in(open_page(), "Kaan Emre Evci", "Kaan.2026")
    page.text_input(key="current_password").input("Kaan.2026")
    page.text_input(key="changed_password").input("new-secret")
    page.text_input(key="changed_password_again").input("new-secret")
    page.button(key="FormSubmitter:change_password-Change password").click()
    page.run()
    assert not page.exception
    assert page.sidebar.success[0].value == "Your password has been changed."
    assert users.sign_in("Kaan Emre Evci", "new-secret") is not None


def test_the_admin_resets_a_password_and_sees_the_new_one():
    page = sign_in(open_page(), "admin", "Admin.2026")
    button_labelled(page, "Reset the password of Kaan Emre Evci").click()
    page.run()
    button_labelled(page, "Reset the password").click()
    page.run()
    assert not page.exception
    new_password = page.code[0].value
    assert users.sign_in("Kaan Emre Evci", new_password) is not None
    assert users.sign_in("Kaan Emre Evci", "Kaan.2026") is None
    button_labelled(page, "Done").click()
    page.run()
    assert len(page.code) == 0                                           # shown only until Done


def test_the_welcome_page_leaves_nothing_behind_for_the_admin_panel():
    """The sign-up fields stay in the session after signing in; their keys must not be used by other pages."""
    page = open_page()
    page.text_input(key="sign_up_name").input("Ece Nur")
    page.text_input(key="sign_up_password").input("typed but not sent")
    page.text_input(key="sign_up_password_again").input("typed but not sent")
    page = sign_in(page, "admin", "Admin.2026")
    assert not page.exception
    assert page.title[0].value == "Admin panel"
    assert len(page.code) == 0                                           # no new password to show


def test_files_that_cannot_be_analysed_show_a_message_not_a_crash():
    sample = (config.SAMPLES_DIR / "guest_fence.csv").read_text()
    never_armed = sample.replace(",1,41.", ",0,41.")                      # the armed column is before lat
    page = sign_in(open_page(), "Ali Yağmur Demirel", "Ali.2026")
    for name, data in [("empty.csv", b""), ("binary.csv", bytes(range(256)) * 10),
                       ("two_columns.csv", b"time_s,lat\n0,41.17\n0.1,41.17\n"),
                       ("never_armed.csv", never_armed.encode())]:
        page.sidebar.file_uploader[0].set_value((name, data, "text/csv")).run()
        assert not page.exception, name
        assert page.sidebar.selectbox(key="log_file").value.name == name  # the upload is selected
        assert page.error[0].value.startswith(f"Could not load {name}:"), name


def test_a_different_file_with_the_same_name_does_not_replace_the_first():
    page = sign_in(open_page(), "Ali Yağmur Demirel", "Ali.2026")
    for sample_name in ["hover_calm_day.csv", "guest_fence.csv"]:
        data = (config.SAMPLES_DIR / sample_name).read_bytes()
        page.sidebar.file_uploader[0].set_value(("flight.csv", data, "text/csv")).run()
    assert not page.exception
    assert page.sidebar.selectbox(key="log_file").value.name == "flight (2).csv"
    assert {"flight.csv", "flight (2).csv"} <= set(page.sidebar.selectbox(key="log_file").options)


def test_a_battery_capacity_of_zero_is_not_accepted():
    """C = 0 would divide by zero in "Remaining %"; the box keeps its last valid value."""
    page = sign_in(open_page(), "Kaan Emre Evci", "Kaan.2026")
    capacity = next(box for box in page.sidebar.number_input if box.label.startswith("C –"))
    capacity.set_value(0.0).run()
    assert not page.exception
    assert next(box for box in page.sidebar.number_input if box.label.startswith("C –")).value == 3000.0
