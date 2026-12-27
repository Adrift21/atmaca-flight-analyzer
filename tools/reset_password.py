"""Set a new password for an account on this computer, e.g. when the admin has forgotten theirs.

Usage (in the project folder, with the virtual environment active):
    python tools/reset_password.py admin
    python tools/reset_password.py "Umut Can Ünlü"
The new password is asked twice and not shown while typing.
"""
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # the project folder, for config and users

import users  # noqa: E402  (after the path change above)


def main(arguments: list[str]) -> int:
    """Ask for the new password of the named account and store it; return the exit code."""
    if len(arguments) != 1:
        print(__doc__)
        return 2
    users.setup()
    user = users.find_user(arguments[0])
    if user is None:
        names = ", ".join(account.name for account in users.list_users())
        print(f"There is no account '{arguments[0]}'. Accounts: {names}")
        return 1
    password = getpass.getpass(f"New password of {user.name}: ")
    repeated = getpass.getpass("New password again: ")
    try:
        users.check_new_password(password, repeated)
    except ValueError as error:
        print(error)
        return 1
    users.set_password(user, password)
    print(f"The password of {user.name} has been changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
