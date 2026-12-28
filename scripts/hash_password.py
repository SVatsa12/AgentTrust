"""Generate a PBKDF2-SHA256 hash for OPERATOR_PASSWORD_HASH."""
import getpass

from server.app.operator_session import hash_password


def main() -> None:
    password = getpass.getpass("Operator password: ")
    if not password:
        raise SystemExit("Password cannot be empty.")
    confirm = getpass.getpass("Confirm password: ")
    if password != confirm:
        raise SystemExit("Passwords do not match.")
    print(hash_password(password))


if __name__ == "__main__":
    main()
