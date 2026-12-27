"""Accounts: sign-up, sign-in, the user list of the admin, and the folder that holds each user's flight files.

The accounts are kept in a small SQLite file (config.USERS_DB); a password only as a salted scrypt hash.
A user's flights are the files in their own folder, config.DATA_DIR / user.folder, so nobody sees another user's
flights unless they are the admin.
"""
import hashlib
import hmac
import os
import re
import secrets
import shutil
import sqlite3
import unicodedata
from contextlib import closing
from datetime import datetime
from pathlib import Path

import config
from models import User
from tools import synthlog

TURKISH_LETTERS = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")   # letters NFKD does not reduce to ASCII
USER_COLUMNS = "id, name, role, folder, created"                  # the columns of a User, in its field order


def run_sql(sql: str, values: tuple = ()) -> list[tuple]:
    """Run one SQL statement on the user database, commit it and return its rows."""
    with closing(sqlite3.connect(config.USERS_DB)) as db:
        with db:                                 # commits when the statement succeeds
            return db.execute(sql, values).fetchall()


def setup() -> None:
    """Create the user database; while it has no user, add config.INITIAL_USERS and copy their sample flights.

    A copy of the source code without samples/ gets the samples generated again first (tools/synthlog.py).
    """
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    run_sql("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL, "
            "folder TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL, created TEXT NOT NULL)")
    if run_sql("SELECT COUNT(*) FROM users")[0][0] > 0:
        return
    synthlog.ensure_samples(config.SAMPLES_DIR)
    for name, role, password, sample_names in config.INITIAL_USERS:
        user = create_user(name, password, role)
        for sample_name in sample_names:
            shutil.copy2(config.SAMPLES_DIR / sample_name, folder_of(user) / sample_name)


def folder_name(name: str) -> str:
    """The folder (and sign-in key) of a user name: "Umut Can Ünlü" -> "umut-can-unlu"."""
    ascii_name = unicodedata.normalize("NFKD", name.translate(TURKISH_LETTERS)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")


def folder_of(user: User) -> Path:
    """The folder of this user's flight files."""
    return config.DATA_DIR / user.folder


def sign_up(name: str, password: str, repeated_password: str) -> User:
    """Create a normal user account; raise ValueError with a message for the page when that is not possible."""
    name = name.strip()
    if not config.NAME_MIN_LENGTH <= len(name) <= config.NAME_MAX_LENGTH:
        raise ValueError(f"The user name must have {config.NAME_MIN_LENGTH} to {config.NAME_MAX_LENGTH} characters.")
    if folder_name(name) == "":
        raise ValueError("The user name needs at least one letter or digit.")
    if not all(letter.isalnum() or letter in config.NAME_EXTRA_LETTERS for letter in name):
        raise ValueError("The user name may contain only letters, digits, spaces, dots, hyphens and apostrophes.")
    check_new_password(password, repeated_password)
    return create_user(name, password, config.USER_ROLE)


def check_new_password(password: str, repeated_password: str) -> None:
    """Raise ValueError with a message for the page when a new password cannot be accepted."""
    if len(password) < config.PASSWORD_MIN_LENGTH:
        raise ValueError(f"The password must have at least {config.PASSWORD_MIN_LENGTH} characters.")
    if password != repeated_password:
        raise ValueError("The two passwords are not the same.")


def create_user(name: str, password: str, role: str) -> User:
    """Add an account and make its folder; raise ValueError if the name (its folder) is taken."""
    created = datetime.now().strftime("%Y-%m-%d %H:%M")
    try:
        run_sql("INSERT INTO users (name, role, folder, password_hash, created) VALUES (?, ?, ?, ?, ?)",
                (name, role, folder_name(name), hash_password(password), created))
    except sqlite3.IntegrityError:
        raise ValueError("This user name is already taken.") from None
    user = find_user(name)
    folder_of(user).mkdir(parents=True, exist_ok=True)
    return user


def sign_in(name: str, password: str) -> User | None:
    """The account with this name and password, or None (the same for an unknown name and a wrong password)."""
    rows = run_sql("SELECT id, password_hash FROM users WHERE folder = ?", (folder_name(name),))
    if len(rows) == 1 and password_matches(password, rows[0][1]):
        return get_user(rows[0][0])
    return None


def change_password(user: User, current_password: str, new_password: str, repeated_password: str) -> None:
    """A user changes their own password; raise ValueError with a message for the page when that is not possible."""
    stored_hash = run_sql("SELECT password_hash FROM users WHERE id = ?", (user.id,))[0][0]
    if not password_matches(current_password, stored_hash):
        raise ValueError("The current password is wrong.")
    check_new_password(new_password, repeated_password)
    set_password(user, new_password)


def reset_password(user: User) -> str:
    """Give the account a new random password (for a user who forgot theirs) and return it, to tell the user."""
    password = "".join(secrets.choice(config.TEMPORARY_PASSWORD_LETTERS)
                       for _ in range(config.TEMPORARY_PASSWORD_LENGTH))
    set_password(user, password)
    return password


def set_password(user: User, password: str) -> None:
    """Store the hash of a new password for the account; the old password stops working."""
    run_sql("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(password), user.id))


def find_user(name: str) -> User | None:
    """The account of this name (capitals, spaces and Turkish letters do not matter), or None."""
    rows = run_sql(f"SELECT {USER_COLUMNS} FROM users WHERE folder = ?", (folder_name(name),))
    return User(*rows[0]) if rows else None


def get_user(user_id: int) -> User | None:
    """The account with this id, or None (e.g. when the admin has deleted it)."""
    rows = run_sql(f"SELECT {USER_COLUMNS} FROM users WHERE id = ?", (user_id,))
    return User(*rows[0]) if rows else None


def list_users() -> list[User]:
    """All accounts, the admin first, then in the order they signed up."""
    rows = run_sql(f"SELECT {USER_COLUMNS} FROM users ORDER BY role = ?, id", (config.USER_ROLE,))
    return [User(*row) for row in rows]


def delete_user(user: User) -> None:
    """Delete an account with all its flight files; the admin account cannot be deleted."""
    if user.role == config.ADMIN_ROLE:
        raise ValueError("The admin account cannot be deleted.")
    if folder_of(user).exists():
        shutil.rmtree(folder_of(user))           # first the files: a failure leaves the account, not orphan files
    run_sql("DELETE FROM users WHERE id = ?", (user.id,))


# ---------------------------------------------------------------- passwords
def hash_password(password: str) -> str:
    """"n$r$p$salt$hash" of the password with a new random salt (only this is stored, never the password)."""
    n, r, p = config.SCRYPT_COST
    salt = os.urandom(config.SALT_BYTES)
    return f"{n}${r}${p}${salt.hex()}${scrypt(password, salt, n, r, p).hex()}"


def password_matches(password: str, stored_hash: str) -> bool:
    """Whether the password gives the stored hash (compared in constant time)."""
    n, r, p, salt_hex, hash_hex = stored_hash.split("$")
    password_hash = scrypt(password, bytes.fromhex(salt_hex), int(n), int(r), int(p))
    return hmac.compare_digest(password_hash.hex(), hash_hex)


def scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    """The 32-byte scrypt hash of a password."""
    return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32)
