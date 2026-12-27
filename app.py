"""The web page: a welcome page with sign-in and sign-up, then the analyzer of the signed-in user's own flights.

The admin gets an admin panel (users and their flight files; deleting them, resetting passwords) and can open any
user's flight. Every signed-in user can change their own password.
Layout only; all calculations are in the other modules.
Run with:  streamlit run app.py
"""
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

import charts
import config
import events
import loader
import metrics
import users
from models import Params, User

ADMIN_PANEL = "Admin panel"                  # the two pages of the admin
FLIGHT_ANALYSIS = "Flight analysis"

st.set_page_config(page_title="ATMACA Flight Analyzer", layout="wide")
# Hide Streamlit's "Press Enter to submit form" hint: in narrow boxes it overlaps the typed text. Enter still submits.
st.html("<style>[data-testid='InputInstructions'] {display: none;}</style>")
users.setup()                                # makes the user database and the demo accounts the first time


@st.cache_data
def load_flight_cached(path_text: str, modified_time: float) -> pd.DataFrame:
    """Load a flight once; the modification time is part of the cache key, so a changed file is read again."""
    return loader.load_flight(Path(path_text))


def show_column_report(csv_path: Path) -> None:
    """Which expected columns the file has (helps when a real log does not load); nothing for a non-CSV file."""
    report = pd.DataFrame(loader.column_report(csv_path), columns=["Needed", "Column in the file", "Found"])
    if len(report) > 0:
        st.dataframe(report, hide_index=True)


def file_date(path: Path) -> str:
    """When the file was saved (uploaded), as "2026-12-22 17:40"."""
    return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")


def file_size(path: Path) -> str:
    """The size of the file, as "264 KB" or "10.5 MB"."""
    size_kb = path.stat().st_size / 1024
    return f"{size_kb:.0f} KB" if size_kb < 1024 else f"{size_kb / 1024:.1f} MB"


def keep_valid_choice(key: str, options: list) -> None:
    """Forget a remembered choice that is no longer offered (e.g. a deleted file), so the first option is shown."""
    if key in st.session_state and st.session_state[key] not in options:
        del st.session_state[key]


# ---------------------------------------------------------------- signing in and out
def signed_in_user() -> User | None:
    """The user of this browser tab, or None; a user deleted by the admin meanwhile is signed out."""
    if "user_id" not in st.session_state:
        return None
    user = users.get_user(st.session_state["user_id"])
    if user is None:
        sign_out()
        st.session_state["notice"] = "Your account has been deleted."
    return user


def sign_out() -> None:
    """Forget everything of this browser tab: the user, the chosen files and pages."""
    st.session_state.clear()


def show_welcome_page() -> None:
    """The first page: what the analyzer does on the left, sign-in and sign-up on the right."""
    st.write("")
    _, intro, _, forms, _ = st.columns([1, 6, 1, 5, 1], vertical_alignment="center")
    intro.title("ATMACA Flight Analyzer")
    intro.caption("Işık University · COMP4902 · Group 20")
    intro.markdown(
        "Analyse the blackbox logs of **ATMACA**, a GPS-assisted, safety-focused 5-inch FPV drone running "
        "INAV 9.1. Upload a log and see:\n"
        "- **Map** – the flight path coloured by flight mode, with home, the fence and the events\n"
        "- **Charts** – altitude, distance, speed, voltage, current and the battery threshold over time\n"
        "- **Events** – mode changes, RTH, link loss, failsafe and fence breaches\n"
        "- **Success criteria** – SC-2 … SC-8 checked automatically\n\n"
        "Your flights are private: only you and the admin can see them."
    )
    with forms.container(border=True):
        if "notice" in st.session_state:
            st.warning(st.session_state.pop("notice"))
        sign_in_tab, sign_up_tab = st.tabs(["Sign in", "Create an account"])
        with sign_in_tab:
            with st.form("sign_in"):
                name = st.text_input("User name", autocomplete="username")
                password = st.text_input("Password", type="password", autocomplete="current-password")
                if st.form_submit_button("Sign in", type="primary", width="stretch"):
                    user = users.sign_in(name, password)
                    if user is None:
                        st.error("Wrong user name or password.")
                    else:
                        st.session_state["user_id"] = user.id
                        st.rerun()
            st.caption("Forgot your password? Ask the admin to reset it.")
        with sign_up_tab, st.form("sign_up"):
            name = st.text_input("User name", key="sign_up_name", autocomplete="username",
                                 help=f"{config.NAME_MIN_LENGTH} to {config.NAME_MAX_LENGTH} characters")
            password = st.text_input("Password", key="sign_up_password", type="password",
                                     autocomplete="new-password",
                                     help=f"At least {config.PASSWORD_MIN_LENGTH} characters")
            repeated = st.text_input("Password again", key="sign_up_password_again", type="password",
                                     autocomplete="new-password")
            if st.form_submit_button("Create account", type="primary", width="stretch"):
                try:
                    user = users.sign_up(name, password, repeated)
                except ValueError as error:
                    st.error(str(error))
                else:
                    st.session_state["user_id"] = user.id
                    st.rerun()


def show_account(user: User) -> None:
    """Top of the sidebar: who is signed in, and the sign-out button."""
    st.sidebar.markdown(f"Signed in as **{user.name}**")
    if user.role == config.ADMIN_ROLE:
        st.sidebar.caption("Administrator: sees every user and their flights")
    st.sidebar.button("Sign out", on_click=sign_out)
    with st.sidebar.expander("Change password"), st.form("change_password", clear_on_submit=True):
        current = st.text_input("Current password", key="current_password", type="password",
                                autocomplete="current-password")
        new = st.text_input("New password", key="changed_password", type="password", autocomplete="new-password",
                            help=f"At least {config.PASSWORD_MIN_LENGTH} characters")
        repeated = st.text_input("New password again", key="changed_password_again", type="password",
                                 autocomplete="new-password")
        if st.form_submit_button("Change password", width="stretch"):
            try:
                users.change_password(user, current, new, repeated)
            except ValueError as error:
                st.error(str(error))
            else:
                st.success("Your password has been changed.")
    st.sidebar.divider()


# ---------------------------------------------------------------- the analyzer
def choose_flight(folder: Path, can_upload: bool) -> tuple[Path, Path, int] | None:
    """Sidebar: upload (into one's own folder), log file and flight; None when the folder has no flight file."""
    if can_upload:
        uploads = st.session_state.get("uploads", 0)
        upload = st.sidebar.file_uploader("Upload a log", type=config.LOG_EXTENSIONS, key=f"upload {uploads}")
        if upload is not None:
            st.session_state["log_file"] = loader.save_upload(folder, upload.name, upload.getvalue())   # show it
            st.session_state["uploads"] = uploads + 1      # a new, empty upload box: the file is saved only once
            st.rerun()
    files = loader.list_log_files(folder)
    if not files:
        return None
    keep_valid_choice("log_file", files)
    path = st.sidebar.selectbox("Log file", files, format_func=lambda file: file.name, key="log_file")
    try:
        flights = loader.flights_in_file(path)   # decodes a blackbox log the first time
    except ValueError as error:
        st.error(str(error))
        st.stop()
    flight_number = 1
    if len(flights) > 1:
        flight_number = st.sidebar.selectbox("Flight", range(1, len(flights) + 1))
    return path, flights[flight_number - 1], flight_number


def params_from_sidebar() -> Params:
    """Sidebar: the safety parameters loaded on the drone, starting from config.DEFAULT_PARAMS.

    The lower limits keep the analysis meaningful (e.g. C = 0 would divide by zero); distances, C and times cannot be
    negative, and r is a fraction.
    """
    st.sidebar.subheader("Parameters on the drone")
    defaults = config.DEFAULT_PARAMS
    sidebar = st.sidebar
    return Params(
        fence_radius_m=sidebar.number_input("R – fence radius [m]", value=defaults.fence_radius_m, min_value=1.0),
        fence_height_m=sidebar.number_input("H – fence height [m]", value=defaults.fence_height_m, min_value=1.0),
        release_margin_m=sidebar.number_input("m – release margin [m]", value=defaults.release_margin_m,
                                              min_value=0.0),
        confirm_s=sidebar.number_input("Breach confirmation time [s]", value=defaults.confirm_s, min_value=0.0),
        capacity_mah=sidebar.number_input("C – battery capacity [mAh]", value=defaults.capacity_mah, min_value=1.0),
        reserve=sidebar.number_input("r – landing reserve (0.20 = 20 %)", value=defaults.reserve, min_value=0.0,
                                     max_value=1.0),
        landing_allowance_mah=sidebar.number_input("L – landing allowance [mAh]",
                                                   value=defaults.landing_allowance_mah, min_value=0.0),
        return_cost_mah_per_m=sidebar.number_input("k – return cost [mAh/m]",
                                                   value=defaults.return_cost_mah_per_m, min_value=0.0),
        warning_s=sidebar.number_input("Battery warning time [s]", value=defaults.warning_s, min_value=0.0),
    )


def show_analysis(title: str, flight_path: Path, params: Params) -> None:
    """The analysis of one flight: cards, cursor, map, criteria, charts, events and data."""
    try:
        df = load_flight_cached(str(flight_path), flight_path.stat().st_mtime)
    except ValueError as error:
        st.error(f"Could not load {flight_path.name}: {error}")
        show_column_report(flight_path)
        st.stop()
    start_s = float(df["time_s"].iloc[0])
    end_s = float(df["time_s"].iloc[-1])
    flight_events = events.find_events(df, params)
    flight_metrics = metrics.compute_metrics(df, flight_events, params)

    st.title(title)
    cards = metrics.summary(df, params)
    for column, card in zip(st.columns(len(cards)), cards):
        column.metric(f"{card.name} [{card.unit}]", card.value)

    cursor_s = st.slider("Time cursor [s]", start_s, end_s, start_s, step=config.CURSOR_STEP_S)

    map_column, table_column = st.columns(config.MAP_TABLE_WIDTHS)
    map_column.plotly_chart(charts.map_figure(df, flight_events, params, cursor_s))
    criteria = charts.criteria_table(flight_metrics)
    table_column.dataframe(criteria.style.map(charts.result_style, subset=["Result"]), hide_index=True,
                           height="content")

    figures = [
        charts.altitude_chart(df, params, cursor_s),
        charts.distance_chart(df, params, cursor_s),
        charts.speed_chart(df, cursor_s),
        charts.voltage_chart(df, cursor_s),
        charts.current_chart(df, cursor_s),
        charts.mah_chart(df, params, cursor_s),
    ]
    chart_columns = st.columns(config.CHART_COLUMNS)
    for index, figure in enumerate(figures):
        chart_columns[index % config.CHART_COLUMNS].plotly_chart(figure)    # charts fill the columns in turn

    st.subheader("Events")
    st.dataframe(charts.events_table(flight_events), hide_index=True, height="content")

    with st.expander("Data"):
        st.dataframe(df.head(config.DATA_PREVIEW_ROWS), hide_index=True)
        show_column_report(flight_path)


def show_own_flights(user: User) -> None:
    """The page of a normal user: upload and analyse their own flights."""
    choice = choose_flight(users.folder_of(user), can_upload=True)
    params = params_from_sidebar()
    if choice is None:
        st.title("ATMACA Flight Analyzer")
        st.info("You have no flights yet. Upload a blackbox log (.TXT or .BBL) or a normalized CSV in the sidebar.")
        return
    path, flight_path, flight_number = choice
    show_analysis(f"ATMACA Flight Analyzer – {path.name} · flight {flight_number}", flight_path, params)


# ---------------------------------------------------------------- the admin
def normal_users() -> list[User]:
    """Every account except the admin's."""
    return [user for user in users.list_users() if user.role != config.ADMIN_ROLE]


def open_flight(user_id: int, path: Path) -> None:
    """Button callback of the admin panel: show this file of this user on the flight analysis page."""
    st.session_state["admin_page"] = FLIGHT_ANALYSIS
    st.session_state["owner_id"] = user_id
    st.session_state["log_file"] = path


def ask_to_confirm(key: str) -> None:
    """Button callback: show the confirmation box with this key (e.g. "delete <file>")."""
    st.session_state["to_confirm"] = key


def forget_confirmation() -> None:
    """Button callback: close the confirmation box."""
    st.session_state.pop("to_confirm", None)


def act_and_forget(action, target: object) -> None:
    """Button callback: do the confirmed action (delete, reset) on its target and close the confirmation box."""
    action(target)
    forget_confirmation()


def show_confirmation(key: str, question: str, label: str, action, target: object) -> None:
    """A box under the clicked button, shown until the admin confirms or cancels action(target)."""
    if st.session_state.get("to_confirm") != key:
        return
    with st.container(border=True):
        st.warning(question)
        yes_column, no_column, _ = st.columns([2, 1, 5])
        yes_column.button(label, type="primary", on_click=act_and_forget, args=(action, target))
        no_column.button("Cancel", on_click=forget_confirmation)


def reset_and_remember(user: User) -> None:
    """Give the user a new random password and keep it, so the admin panel can show it to the admin."""
    st.session_state["reset_result"] = (user.id, users.reset_password(user))


def forget_new_password() -> None:
    """Button callback: stop showing the new password."""
    st.session_state.pop("reset_result", None)


def show_new_password(user: User) -> None:
    """The password the admin has just given this user, until the admin clicks Done."""
    user_id, password = st.session_state.get("reset_result", (None, ""))
    if user_id != user.id:
        return
    with st.container(border=True):
        st.success(f"The new password of **{user.name}**. Give it to them; they can change it in the sidebar after "
                   "signing in. It cannot be shown again after Done.")
        st.code(password, language=None)
        st.button("Done", on_click=forget_new_password)


def show_admin_panel() -> None:
    """Users, their flight files and the buttons to open or delete them."""
    st.title("Admin panel")
    accounts = normal_users()
    files_of = {user.id: loader.list_log_files(users.folder_of(user)) for user in accounts}
    users_column, files_column, _ = st.columns([1, 1, 4])
    users_column.metric("Users", len(accounts), border=True)
    files_column.metric("Flight files", sum(len(files) for files in files_of.values()), border=True)

    st.subheader("All users")
    if not accounts:
        st.info("Nobody has signed up yet.")
        return
    overview = pd.DataFrame([{
        "User": user.name,
        "Signed up": user.created,
        "Flight files": len(files_of[user.id]),
        "Newest file": max((file_date(path) for path in files_of[user.id]), default="–"),
    } for user in accounts])
    st.dataframe(overview, hide_index=True)

    st.subheader("Flights of a user")
    names = {user.id: user.name for user in accounts}
    keep_valid_choice("panel_user_id", list(names))
    user_id = st.selectbox("User", list(names), format_func=names.get, key="panel_user_id")
    user = next(account for account in accounts if account.id == user_id)
    files = files_of[user.id]
    if not files:
        st.info(f"{user.name} has no flight files.")
    for path in files:
        name_column, date_column, size_column, open_column, delete_column = st.columns(
            [5, 2, 1, 1, 1], vertical_alignment="center")
        name_column.write(path.name)
        date_column.write(file_date(path))
        size_column.write(file_size(path))
        open_column.button("Open", key=f"open {path}", on_click=open_flight, args=(user.id, path))
        delete_column.button("Delete", key=f"delete {path}", on_click=ask_to_confirm, args=(f"delete {path}",))
        show_confirmation(f"delete {path}", f"Delete **{path.name}** of **{user.name}**? This cannot be undone.",
                          "Delete the file", loader.delete_log_file, path)
    st.write("")
    reset_column, delete_column, _ = st.columns([1, 1, 2])
    reset_column.button(f"Reset the password of {user.name}", icon=":material/key:", width="stretch",
                        on_click=ask_to_confirm, args=(f"reset {user.id}",))
    delete_column.button(f"Delete the account of {user.name}", icon=":material/person_remove:", width="stretch",
                         on_click=ask_to_confirm, args=(f"delete user {user.id}",))
    show_confirmation(f"reset {user.id}", f"Give **{user.name}** a new random password? Their current password "
                                          "stops working.", "Reset the password", reset_and_remember, user)
    show_confirmation(f"delete user {user.id}", f"Delete the account **{user.name}** and its {len(files)} flight "
                                                "files? This cannot be undone.", "Delete the account",
                      users.delete_user, user)
    show_new_password(user)


def show_any_flight() -> None:
    """The admin's flight analysis: choose a user, then one of their files and flights."""
    accounts = normal_users()
    if not accounts:
        st.title("Flight analysis")
        st.info("Nobody has signed up yet.")
        return
    names = {user.id: user.name for user in accounts}
    keep_valid_choice("owner_id", list(names))
    owner_id = st.sidebar.selectbox("User", list(names), format_func=names.get, key="owner_id")
    owner = next(account for account in accounts if account.id == owner_id)
    choice = choose_flight(users.folder_of(owner), can_upload=False)
    params = params_from_sidebar()
    if choice is None:
        st.title("Flight analysis")
        st.info(f"{owner.name} has no flight files.")
        return
    path, flight_path, flight_number = choice
    show_analysis(f"{owner.name} – {path.name} · flight {flight_number}", flight_path, params)


# ---------------------------------------------------------------- page
signed_in = signed_in_user()
if signed_in is None:
    show_welcome_page()
    st.stop()
show_account(signed_in)
if signed_in.role == config.ADMIN_ROLE:
    if st.sidebar.radio("Page", [ADMIN_PANEL, FLIGHT_ANALYSIS], key="admin_page") == ADMIN_PANEL:
        show_admin_panel()
    else:
        show_any_flight()
else:
    show_own_flights(signed_in)
