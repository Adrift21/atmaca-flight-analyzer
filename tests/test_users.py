"""Tests for users.py: sign-up, sign-in, the demo accounts, private folders and deleting accounts."""
import sqlite3
from contextlib import closing

import pytest

import config
import loader
import users


@pytest.fixture(autouse=True)
def empty_data_dir(tmp_path, monkeypatch):
    """Every test gets its own empty data folder and user database."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "USERS_DB", tmp_path / "data" / "users.db")
    monkeypatch.setattr(config, "SCRYPT_COST", (2 ** 4, 8, 1))         # fast; the cost is stored in every hash
    users.setup()


def test_setup_creates_the_demo_accounts_with_their_flights():
    accounts = users.list_users()
    assert [user.name for user in accounts] == [name for name, _, _, _ in config.INITIAL_USERS]
    assert accounts[0].role == config.ADMIN_ROLE
    for user, (_, _, password, sample_names) in zip(accounts, config.INITIAL_USERS):
        files = [path.name for path in loader.list_log_files(users.folder_of(user))]
        assert files == sorted(sample_names), user.name
        assert users.sign_in(user.name, password) == user


def test_setup_without_samples_makes_them_again(tmp_path, monkeypatch):
    """A copy of the source code without samples/: the samples are generated, every account gets its flights."""
    samples = config.SAMPLES_DIR
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "source_only")
    monkeypatch.setattr(config, "USERS_DB", tmp_path / "source_only" / "users.db")
    monkeypatch.setattr(config, "SAMPLES_DIR", tmp_path / "samples")
    users.setup()
    accounts = users.list_users()
    assert [user.name for user in accounts] == [name for name, _, _, _ in config.INITIAL_USERS]
    for user, (_, _, password, sample_names) in zip(accounts, config.INITIAL_USERS):
        files = [path.name for path in loader.list_log_files(users.folder_of(user))]
        assert files == sorted(sample_names), user.name
        assert users.sign_in(user.name, password) == user
    for path in samples.iterdir():                # the same files as the samples of the project
        assert (tmp_path / "samples" / path.name).read_bytes() == path.read_bytes(), path.name


def test_setup_adds_the_demo_accounts_only_once():
    users.setup()
    assert len(users.list_users()) == len(config.INITIAL_USERS)


def test_folder_name_is_plain_ascii():
    assert users.folder_name("Umut Can Ünlü") == "umut-can-unlu"
    assert users.folder_name("  Ali Yağmur  DEMİREL ") == "ali-yagmur-demirel"
    assert users.folder_name("Şule Çığ-Öz") == "sule-cig-oz"
    assert users.folder_name("!!!") == ""


def test_sign_up_then_sign_in():
    user = users.sign_up(" Ece Nur ", "secret-pass", "secret-pass")
    assert user.name == "Ece Nur"
    assert user.role == config.USER_ROLE
    assert users.folder_of(user).is_dir()
    assert users.sign_in("Ece Nur", "secret-pass") == user
    assert users.sign_in("ece nur", "secret-pass") == user             # capitals and spaces do not matter
    assert users.sign_in("Ece Nur", "wrong-pass") is None
    assert users.sign_in("Nobody", "secret-pass") is None


def test_sign_up_problems_are_explained():
    with pytest.raises(ValueError, match="already taken"):
        users.sign_up("kaan emre EVCİ", "secret-pass", "secret-pass")  # same folder as "Kaan Emre Evci"
    with pytest.raises(ValueError, match="already taken"):
        users.sign_up("Admin", "secret-pass", "secret-pass")
    with pytest.raises(ValueError, match="characters"):
        users.sign_up("Al", "secret-pass", "secret-pass")
    with pytest.raises(ValueError, match="letter or digit"):
        users.sign_up("---", "secret-pass", "secret-pass")
    for markdown_name in ["![x](http://example.com/a.png)", "**Ece**", "Ece_Nur", "<b>Ece</b>", "Ece #1"]:
        with pytest.raises(ValueError, match="only letters, digits"):
            users.sign_up(markdown_name, "secret-pass", "secret-pass")
    assert users.sign_up("Şule Çığ-O'Neil Jr.", "secret-pass", "secret-pass").folder == "sule-cig-o-neil-jr"
    with pytest.raises(ValueError, match="at least 8"):
        users.sign_up("Ece Nur", "short", "short")
    with pytest.raises(ValueError, match="not the same"):
        users.sign_up("Ece Nur", "secret-pass", "secret-pasS")
    assert users.find_user("Ece Nur") is None


def test_only_a_salted_hash_of_the_password_is_stored():
    users.sign_up("Ece Nur", "secret-pass", "secret-pass")
    users.sign_up("Can Su", "secret-pass", "secret-pass")
    with closing(sqlite3.connect(config.USERS_DB)) as db:
        hashes = [row[0] for row in db.execute("SELECT password_hash FROM users WHERE name IN ('Ece Nur', 'Can Su')")]
    assert len(hashes) == 2
    assert hashes[0] != hashes[1]                                       # different salts
    for stored_hash in hashes:
        assert "secret-pass" not in stored_hash
        assert users.password_matches("secret-pass", stored_hash)


def test_users_have_separate_folders():
    kaan = users.find_user("Kaan Emre Evci")
    umut = users.find_user("Umut Can Ünlü")
    loader.save_upload(users.folder_of(kaan), "LOG00001.TXT", b"kaan's log")
    assert "LOG00001.TXT" in [path.name for path in loader.list_log_files(users.folder_of(kaan))]
    assert "LOG00001.TXT" not in [path.name for path in loader.list_log_files(users.folder_of(umut))]


def test_deleting_a_user_deletes_the_account_and_its_flights():
    ali = users.find_user("Ali Yağmur Demirel")
    users.delete_user(ali)
    assert users.get_user(ali.id) is None
    assert users.sign_in("Ali Yağmur Demirel", "Ali.2026") is None
    assert not users.folder_of(ali).exists()
    assert users.find_user("Kaan Emre Evci") is not None


def test_the_admin_cannot_be_deleted():
    with pytest.raises(ValueError, match="admin"):
        users.delete_user(users.find_user("admin"))
    assert users.find_user("admin") is not None


def test_a_user_changes_their_own_password():
    kaan = users.find_user("Kaan Emre Evci")
    with pytest.raises(ValueError, match="current password is wrong"):
        users.change_password(kaan, "wrong-pass", "new-secret", "new-secret")
    with pytest.raises(ValueError, match="not the same"):
        users.change_password(kaan, "Kaan.2026", "new-secret", "new-secreT")
    with pytest.raises(ValueError, match="at least 8"):
        users.change_password(kaan, "Kaan.2026", "short", "short")
    assert users.sign_in("Kaan Emre Evci", "Kaan.2026") == kaan               # unchanged after the refusals
    users.change_password(kaan, "Kaan.2026", "new-secret", "new-secret")
    assert users.sign_in("Kaan Emre Evci", "new-secret") == kaan
    assert users.sign_in("Kaan Emre Evci", "Kaan.2026") is None


def test_a_reset_gives_a_new_random_password():
    umut = users.find_user("Umut Can Ünlü")
    password = users.reset_password(umut)
    assert len(password) == config.TEMPORARY_PASSWORD_LENGTH
    assert set(password) <= set(config.TEMPORARY_PASSWORD_LETTERS)
    assert users.sign_in("Umut Can Ünlü", password) == umut
    assert users.sign_in("Umut Can Ünlü", "Umut.2026") is None
    assert users.reset_password(umut) != password


def test_the_command_line_tool_sets_the_admins_password(monkeypatch):
    from tools import reset_password
    answers = iter(["new-admin-pass", "new-admin-pass"])
    monkeypatch.setattr(reset_password.getpass, "getpass", lambda prompt: next(answers))
    assert reset_password.main(["admin"]) == 0
    assert users.sign_in("admin", "new-admin-pass") is not None
    assert reset_password.main(["Nobody"]) == 1
    answers = iter(["new-admin-pass", "other-pass"])
    assert reset_password.main(["admin"]) == 1                             # the two passwords differ
    assert users.sign_in("admin", "new-admin-pass") is not None
